//! Cold corroboration of at most four source-derived right-hand-side crops.
use super::{
    MediaError, VisualConfig, VisualFactor, VisualRegion, capture_input, hash_text, read_cache,
    sha256, staging, take_png,
};
use serde_json::json;
use std::{path::Path, time::Duration};

pub(super) async fn cold_factors(
    dir: &Path,
    cfg: &VisualConfig<'_>,
    regions: &[VisualRegion],
) -> Result<Vec<VisualFactor>, MediaError> {
    // No formula may be published without two distinct source crops separated by 30 s.
    // Avoid loading either model when the verified geometry already rules that out.
    let possible = regions.iter().any(|a| {
        a.model_input_sha256.is_some()
            && regions.iter().any(|b| {
                b.model_input_sha256.is_some()
                    && a.timestamp_us.abs_diff(b.timestamp_us) >= 30_000_000
                    && a.crop_rgb_sha256 != b.crop_rgb_sha256
            })
    });
    if !possible {
        return Ok(Vec::new());
    }
    let mut inputs = std::collections::BTreeSet::new();
    for r in regions {
        if let Some(key) = &r.model_input_sha256 {
            inputs.insert(key.as_str());
        }
    }
    if !cfg.models.is_absolute() || cfg.paddle_python.is_some_and(|p| !p.is_absolute()) {
        return Err(MediaError::InvalidOutput);
    }
    let script = cfg.worker.with_file_name("reader_formula_job.py");
    let mut votes = json!({"regions":regions,"pix":{},"paddle":{}});
    for (model, python) in [
        ("pix", cfg.python),
        ("paddle", cfg.paddle_python.unwrap_or(cfg.python)),
    ] {
        for &key in &inputs {
            if !hash_text(key) {
                return Err(MediaError::InvalidOutput);
            }
            let png = read_cache(
                dir,
                &Path::new("model-inputs").join(format!("{key}.png")),
                2 * 1024 * 1024,
            )?;
            if sha256(png.as_slice()).map_err(staging)? != key || take_png(&png).is_none() {
                return Err(MediaError::InvalidOutput);
            }
            let args = vec![
                "-I".into(),
                "-B".into(),
                script.as_os_str().into(),
                model.into(),
                cfg.models.as_os_str().into(),
                dir.as_os_str().into(),
                key.into(),
            ];
            capture_input(
                python,
                args,
                256 * 1024,
                None,
                Duration::from_secs(180),
                &[],
            )
            .await?;
            let raw = read_cache(dir, Path::new(&format!("{model}-{key}.json")), 32 * 1024)?;
            let vote: serde_json::Value =
                serde_json::from_slice(&raw).map_err(|_| MediaError::InvalidOutput)?;
            if vote["image_sha256"].as_str() != Some(key)
                || !vote["latex"].as_str().is_some_and(|s| s.len() <= 8192)
            {
                return Err(MediaError::InvalidOutput);
            }
            votes[model][key] = vote["latex"].clone();
        }
    }
    let req = serde_json::to_vec(&votes).map_err(|_| MediaError::InvalidOutput)?;
    let args = vec!["-I".into(), "-B".into(), script.into(), "merge".into()];
    let out = capture_input(
        cfg.python,
        args,
        128 * 1024,
        None,
        Duration::from_secs(30),
        &req,
    )
    .await?;
    serde_json::from_slice(&out.stdout).map_err(|_| MediaError::InvalidOutput)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn no_corroborating_pair_needs_no_formula_models_or_interpreter() {
        let unused = Path::new("not-installed");
        let cfg = VisualConfig {
            claims: &[],
            stream: 0,
            python: unused,
            worker: unused,
            cache: None,
            models: unused,
            paddle_python: None,
            scratch: unused,
        };
        assert!(cold_factors(unused, &cfg, &[]).await.unwrap().is_empty());
        let candidate = |stamp| VisualRegion {
            timestamp_us: stamp,
            box_xyxy: [0, 0, 10, 10],
            crop_sha256: "c".into(),
            crop_rgb_sha256: format!("{stamp}"),
            model_input_sha256: Some("f".repeat(64)),
            citation_id: "id".into(),
        };
        assert!(
            cold_factors(unused, &cfg, &[candidate(0), candidate(29_999_999)])
                .await
                .unwrap()
                .is_empty()
        );
        assert!(
            cold_factors(unused, &cfg, &[candidate(0), candidate(30_000_000)])
                .await
                .is_err()
        );
    }
}
