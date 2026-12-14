// SPDX-License-Identifier: GPL-2.0-only
//! Headless Rust CLI runner for NekoDrop backend diagnostics, manifest validation, and live service queries.

use nekodrop_contracts::plugin_manifest::PluginManifest;
use nekodrop_contracts::radio_manifest::{RadioBus, RadioPluginManifest};
use nekodrop_contracts::service_protocol;
use nekodrop_core::plugin_host::PluginHost;
use std::collections::BTreeSet;
use std::path::Path;
use std::time::Duration;

#[tokio::main]
async fn main() -> std::process::ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("status") => cmd_status().await,
        Some("verify-manifests") => {
            let root = args.get(1).map(String::as_str).unwrap_or(".");
            cmd_verify_manifests(Path::new(root))
        }
        Some("plugins") => {
            let root = args.get(1).map(String::as_str).unwrap_or(".");
            cmd_plugins(Path::new(root))
        }
        Some("sandbox-info") => {
            let module_id = args.get(1).map(String::as_str).unwrap_or("");
            cmd_sandbox_info(module_id)
        }
        Some("store-verify") => {
            let index = args.get(1).map(String::as_str).unwrap_or("");
            let sig = args.get(2).map(String::as_str).unwrap_or("");
            cmd_store_verify(Path::new(index), Path::new(sig))
        }
        Some("update-parse") => {
            let file = args.get(1).map(String::as_str).unwrap_or("");
            let cur = args.get(2).map(String::as_str).unwrap_or("0.0.0");
            let preview = args.iter().any(|a| a == "--preview");
            cmd_update_parse(Path::new(file), cur, preview)
        }
        Some("daemon") => cmd_daemon(args.get(1).is_some_and(|a| a == "--events")).await,
        Some("selftest") => cmd_selftest(),
        _ => {
            println!("Usage: nekodrop-cli <status | verify-manifests [repo-root] | plugins <dir> | sandbox-info <module-id> | store-verify <index.json> <index.json.sig> | update-parse <releases.json> <current-ver> [--preview] | daemon [--events] | selftest>");
            std::process::ExitCode::SUCCESS
        }
    }
}

async fn cmd_status() -> std::process::ExitCode {
    #[cfg(windows)]
    {
        match nekodrop_core::service_link::fetch_one_shot_state(
            service_protocol::CONTROL_PIPE_PATH,
            Duration::from_secs(3),
        )
        .await
        {
            Ok(state) => {
                println!(
                    "{}",
                    serde_json::to_string_pretty(&state).unwrap_or_default()
                );
                std::process::ExitCode::SUCCESS
            }
            Err(e) => {
                eprintln!("Cannot query NekoDropService: {e}");
                std::process::ExitCode::FAILURE
            }
        }
    }
    #[cfg(not(windows))]
    {
        eprintln!("Windows named pipe status not supported on this OS");
        std::process::ExitCode::FAILURE
    }
}

fn cmd_verify_manifests(root: &Path) -> std::process::ExitCode {
    let mut errors = 0usize;
    let mut radio_ok = 0usize;
    let mut manifest_pci_ids: BTreeSet<(String, String)> = BTreeSet::new();
    for dir in ["iwxradio", "mtradio", "mtkradio", "rtw89radio"] {
        let p = root.join(dir).join("radio.json");
        match std::fs::read_to_string(&p)
            .map_err(|e| e.to_string())
            .and_then(|s| RadioPluginManifest::parse(&s).map_err(|e| e.to_string()))
        {
            Ok(m) => {
                radio_ok += 1;
                for hw in &m.hardware {
                    if hw.bus == RadioBus::Pci {
                        manifest_pci_ids.insert((
                            hw.vid.trim().to_ascii_uppercase(),
                            hw.pid.trim().to_ascii_uppercase(),
                        ));
                    }
                }
                println!("OK radio  : {} ({} hw entries)", m.id, m.hardware.len());
            }
            Err(e) => {
                errors += 1;
                eprintln!("FAIL radio {}: {e}", p.display());
            }
        }
    }

    errors += verify_pci_catalog_consistency(root, &manifest_pci_ids);

    let mut module_ok = 0usize;
    let mod_root = root.join("app").join("client").join("modules");
    if let Ok(entries) = std::fs::read_dir(&mod_root) {
        let mut dirs: Vec<_> = entries.filter_map(|e| e.ok().map(|e| e.path())).collect();
        dirs.sort();
        for d in dirs {
            let p = d.join("plugin.json");
            if !p.exists() {
                continue;
            }
            match std::fs::read_to_string(&p)
                .map_err(|e| e.to_string())
                .and_then(|s| PluginManifest::parse(&s, true).map_err(|e| e.to_string()))
            {
                Ok(m) => {
                    module_ok += 1;
                    println!("OK module : {} (api={}, kind={})", m.id, m.api, m.kind);
                }
                Err(e) => {
                    errors += 1;
                    eprintln!("FAIL module {}: {e}", p.display());
                }
            }
        }
    }

    println!("Verified {radio_ok} radio manifests and {module_ok} built-in module manifests ({errors} errors).");
    if errors == 0 {
        std::process::ExitCode::SUCCESS
    } else {
        std::process::ExitCode::FAILURE
    }
}

/// External winawdl rtlradio PCIe IDs that live in regproxy INF but have no in-tree radio.json.
fn is_external_rtlradio_pci(vid: &str, pid: &str) -> bool {
    vid == "10EC" && matches!(pid, "8852" | "A85A" | "B852" | "B85B" | "C822" | "C852")
}

/// Extracts uppercase `(VID, PID)` pairs from `PCI\VEN_XXXX&DEV_YYYY` tokens in an INF file.
fn extract_inf_pci_ids(content: &str) -> BTreeSet<(String, String)> {
    let mut ids = BTreeSet::new();
    let upper = content.to_ascii_uppercase();
    let bytes = upper.as_bytes();
    let needle = b"PCI\\VEN_";
    let mut pos = 0usize;
    while let Some(found) = upper[pos..].find("PCI\\VEN_") {
        let start = pos + found + needle.len();
        if start + 13 <= bytes.len() && &bytes[start + 4..start + 9] == b"&DEV_" {
            let vid = &upper[start..start + 4];
            let pid = &upper[start + 9..start + 13];
            if vid.bytes().all(|b| b.is_ascii_hexdigit())
                && pid.bytes().all(|b| b.is_ascii_hexdigit())
            {
                ids.insert((vid.to_string(), pid.to_string()));
            }
        }
        pos = start;
    }
    ids
}

fn verify_pci_catalog_consistency(
    root: &Path,
    manifest_pci_ids: &BTreeSet<(String, String)>,
) -> usize {
    let mut errors = 0usize;
    let inf_path = root.join("driver").join("regproxy").join("winawdl_regproxy.inf");
    if let Ok(inf_text) = std::fs::read_to_string(&inf_path) {
        let inf_ids = extract_inf_pci_ids(&inf_text);
        for (vid, pid) in manifest_pci_ids {
            if !inf_ids.contains(&(vid.clone(), pid.clone())) {
                errors += 1;
                eprintln!(
                    "FAIL drift: PCI {vid}:{pid} in radio.json is missing from {}",
                    inf_path.display()
                );
            }
        }
        for (vid, pid) in &inf_ids {
            if !is_external_rtlradio_pci(vid, pid)
                && !manifest_pci_ids.contains(&(vid.clone(), pid.clone()))
            {
                errors += 1;
                eprintln!(
                    "FAIL drift: PCI {vid}:{pid} in {} is missing from in-tree radio.json manifests",
                    inf_path.display()
                );
            }
        }
        println!(
            "OK pci-inf: {} in-tree radio.json PCI IDs cross-checked against {} INF entries",
            manifest_pci_ids.len(),
            inf_ids.len()
        );
    }

    for (label, rel) in [
        ("C# CardCatalog.cs", "app/service/CardCatalog.cs"),
        ("Rust card_catalog.rs", "rust/crates/nekodrop-service/src/card_catalog.rs"),
    ] {
        let path = root.join(rel);
        if let Ok(src) = std::fs::read_to_string(&path) {
            let upper = src.to_ascii_uppercase();
            for (vid, pid) in manifest_pci_ids {
                let quoted_pid = format!("\"{pid}\"");
                if !upper.contains(&quoted_pid) {
                    errors += 1;
                    eprintln!("FAIL drift: PCI {vid}:{pid} in radio.json is missing from {label}");
                }
            }
        }
    }

    errors
}

fn cmd_plugins(root: &Path) -> std::process::ExitCode {
    let host = PluginHost::load(root);
    println!("Loaded {} plugin(s), {} broken.", host.engines.len(), host.broken.len());
    for e in &host.engines {
        println!(
            "  {} v{} (api={}, kind={}, sendsUrls={}, dynamicNet={})",
            e.manifest.id,
            e.manifest.version,
            e.manifest.api,
            e.manifest.kind,
            e.sends_urls(),
            e.supports_dynamic_network()
        );
    }
    for (folder, err) in &host.broken {
        eprintln!("  BROKEN {folder}: {err}");
    }
    std::process::ExitCode::SUCCESS
}

fn cmd_sandbox_info(module_id: &str) -> std::process::ExitCode {
    if module_id.trim().is_empty() {
        eprintln!("Usage: nekodrop-cli sandbox-info <module-id>");
        return std::process::ExitCode::FAILURE;
    }
    let cname = nekodrop_core::sandbox::container_name(module_id);
    let sid = nekodrop_core::sandbox::derive_container_sid(module_id).ok();
    println!(
        "{}",
        serde_json::json!({
            "moduleId": module_id,
            "containerName": cname,
            "containerSid": sid,
        })
    );
    std::process::ExitCode::SUCCESS
}

fn cmd_store_verify(index_path: &Path, sig_path: &Path) -> std::process::ExitCode {
    let Ok(index_bytes) = std::fs::read(index_path) else {
        eprintln!("cannot read {}", index_path.display());
        return std::process::ExitCode::FAILURE;
    };
    let Ok(sig_text) = std::fs::read_to_string(sig_path) else {
        eprintln!("cannot read {}", sig_path.display());
        return std::process::ExitCode::FAILURE;
    };
    let verified = nekodrop_core::store::verify_index_signature(&index_bytes, &sig_text, None);
    let mut problems = Vec::new();
    let index_text = String::from_utf8_lossy(&index_bytes);
    let plugins = nekodrop_core::store::parse_index(
        &index_text,
        nekodrop_core::store::OFFICIAL_SOURCE,
        verified,
        &mut problems,
    )
    .unwrap_or_default();
    let themes = nekodrop_core::store::parse_themes(
        &index_text,
        nekodrop_core::store::OFFICIAL_SOURCE,
        verified,
        &mut problems,
    );
    println!(
        "{}",
        serde_json::json!({
            "verified": verified,
            "pluginCount": plugins.len(),
            "themeCount": themes.len(),
            "problems": problems,
        })
    );
    if verified {
        std::process::ExitCode::SUCCESS
    } else {
        std::process::ExitCode::FAILURE
    }
}

fn cmd_update_parse(releases_path: &Path, current: &str, preview: bool) -> std::process::ExitCode {
    let Some(cur) = nekodrop_core::updater::NumericVersion::parse(current) else {
        eprintln!("invalid current version: {current}");
        return std::process::ExitCode::FAILURE;
    };
    let Ok(json) = std::fs::read_to_string(releases_path) else {
        eprintln!("cannot read {}", releases_path.display());
        return std::process::ExitCode::FAILURE;
    };
    match nekodrop_core::updater::parse_releases(&json, cur, preview) {
        Ok(rel) => {
            println!("{}", serde_json::json!({ "release": rel }));
            std::process::ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("{e}");
            std::process::ExitCode::FAILURE
        }
    }
}

// Legacy clients expect one reply per line in input order. The bridge opts
// into multiplexing with --events and correlates responses by id.
async fn cmd_daemon(multiplex: bool) -> std::process::ExitCode {
    use serde_json::{json, Value};
    use std::io::{self, BufRead, Write};
    use std::sync::Arc;

    fn emit(frame: Value) -> io::Result<()> {
        let mut out = io::stdout().lock();
        writeln!(out, "{frame}")?;
        out.flush()
    }

    let state = match nekodrop_core::daemon::DaemonState::open() {
        Ok(state) => Arc::new(state),
        Err(err) => {
            eprintln!("Cannot initialize daemon paths: {err}");
            return std::process::ExitCode::FAILURE;
        }
    };
    let event_writer = multiplex.then(|| {
        let mut events = state.subscribe();
        tokio::spawn(async move {
            use tokio::sync::broadcast::error::RecvError;
            loop {
                match events.recv().await {
                    Ok(frame) => emit(frame)?,
                    Err(RecvError::Lagged(_)) => emit(json!({"event":"runtime.resync","data":{}}))?,
                    Err(RecvError::Closed) => return Ok::<(), io::Error>(()),
                }
            }
        })
    });
    let mut jobs = tokio::task::JoinSet::new();
    let mut quit = None;
    for line in io::stdin().lock().lines().map_while(Result::ok) {
        if line.trim().is_empty() {
            continue;
        }
        let Ok(req) = serde_json::from_str::<Value>(&line) else {
            if emit(json!({"id":null,"ok":false,"error":"invalid JSON"})).is_err() {
                break;
            }
            continue;
        };
        let method = req["method"].as_str().unwrap_or_default();
        if method == "quit" {
            quit = Some(req["id"].clone());
            break;
        }
        // Only independent read-only work can pass earlier commands.
        // Settings reads and writes stay on the ordered input lane.
        if multiplex && matches!(method, "plugins.list" | "store.verify" | "updater.parse") {
            if jobs.len() >= 4 && !matches!(jobs.join_next().await, Some(Ok(Ok(())))) {
                return std::process::ExitCode::FAILURE;
            }
            let state = state.clone();
            jobs.spawn_blocking(move || emit(state.handle_request(&req)));
            continue;
        }
        if emit(state.handle_ordered(&req).await).is_err() {
            return std::process::ExitCode::FAILURE;
        }
    }
    while let Some(result) = jobs.join_next().await {
        if !matches!(result, Ok(Ok(()))) {
            return std::process::ExitCode::FAILURE;
        }
    }
    // No worker retains the runtime after the join loop. Close producers
    // before waiting for the event stream to drain and acknowledging quit.
    let Some(state) = Arc::into_inner(state) else {
        return std::process::ExitCode::FAILURE;
    };
    state.shutdown().await;
    if let Some(writer) = event_writer {
        if !matches!(writer.await, Ok(Ok(()))) {
            return std::process::ExitCode::FAILURE;
        }
    }
    if let Some(id) = quit {
        let _ = emit(json!({"id":id,"ok":true,"result":{"bye":true}}));
    }
    std::process::ExitCode::SUCCESS
}

fn cmd_selftest() -> std::process::ExitCode {
    if nekodrop_core::identity::normalize_email(" Test@Example.COM ") != "test@example.com" {
        eprintln!("nekodrop-cli selftest failed: identity::normalize_email");
        return std::process::ExitCode::FAILURE;
    }
    if !nekodrop_core::networking::is_private_ipv4(std::net::Ipv4Addr::new(192, 168, 1, 10)) {
        eprintln!("nekodrop-cli selftest failed: networking::is_private_ipv4");
        return std::process::ExitCode::FAILURE;
    }
    let sid = nekodrop_core::airdrop_engine::generate_service_id();
    if sid.len() != 12 {
        eprintln!("nekodrop-cli selftest failed: airdrop_engine::generate_service_id");
        return std::process::ExitCode::FAILURE;
    }
    if nekodrop_core::updater::NumericVersion::parse("v3.0.2-alpha").is_some()
        || nekodrop_core::updater::NumericVersion::parse("v3.0.2").is_none()
    {
        eprintln!("nekodrop-cli selftest failed: updater::NumericVersion");
        return std::process::ExitCode::FAILURE;
    }
    if nekodrop_core::store::normalize_repo("https://github.com/zheznanohana/nekodrop-store.git")
        .as_deref()
        != Some("zheznanohana/nekodrop-store")
    {
        eprintln!("nekodrop-cli selftest failed: store::normalize_repo");
        return std::process::ExitCode::FAILURE;
    }
    if nekodrop_core::sandbox::container_name("org.example.demo")
        != "nekodrop.module.org.example.demo"
    {
        eprintln!("nekodrop-cli selftest failed: sandbox::container_name");
        return std::process::ExitCode::FAILURE;
    }
    let mod_count = nekodrop_core::modules::Modules::ALL.len();
    println!(
        "nekodrop-cli (rust) selftest: ok ({mod_count} core modules, identity/net/engine/updater/store/sandbox checks ok)"
    );
    std::process::ExitCode::SUCCESS
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extract_inf_pci_ids_parses_mixed_case_and_subsys() {
        let sample = r#"
%DeviceDesc% = RegProxy, PCI\VEN_8086&DEV_E440&SUBSYS_00948086
%DeviceDesc% = RegProxy, pci\ven_14c3&dev_7925
%DeviceDesc% = RegProxy, PCI\VEN_10EC&DEV_8922
"#;
        let ids = extract_inf_pci_ids(sample);
        assert!(ids.contains(&("8086".into(), "E440".into())));
        assert!(ids.contains(&("14C3".into(), "7925".into())));
        assert!(ids.contains(&("10EC".into(), "8922".into())));
        assert_eq!(ids.len(), 3);
    }
}
