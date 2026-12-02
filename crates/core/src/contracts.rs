//! Offline validators shared by the Worker and knowledge pipeline.
use serde_json::{Value, json};
use std::collections::HashSet;
use std::sync::LazyLock;

pub(crate) fn validator(reference: &str) -> jsonschema::Validator {
    let mut options = jsonschema::options();
    for source in [
        include_str!("../../../contracts/rpc.schema.json"),
        include_str!("../../../contracts/domain.schema.json"),
        include_str!("../../../contracts/knowledge.schema.json"),
    ] {
        let schema: Value = serde_json::from_str(source).expect("embedded contract");
        let id = schema["$id"].as_str().expect("contract URI").to_owned();
        options = options.with_resource(id, jsonschema::Resource::from_contents(schema));
    }
    options
        .build(&json!({"$ref": reference}))
        .expect("valid embedded contract")
}

static TRANSCRIPT: LazyLock<jsonschema::Validator> = LazyLock::new(|| {
    validator("https://videosift.local/contracts/v0.1/domain.schema.json#/$defs/Transcript")
});

pub(crate) fn valid_transcript(value: &Value) -> bool {
    if !TRANSCRIPT.is_valid(value) {
        return false;
    }
    let mut evidence = HashSet::new();
    let mut previous = 0.0;
    value["segments"]
        .as_array()
        .expect("validated array")
        .iter()
        .all(|segment| {
            // The schema limits integer milliseconds to the exactly representable range.
            let (Some(start), Some(end), Some(id)) = (
                segment["start_ms"].as_f64(),
                segment["end_ms"].as_f64(),
                segment["evidence_id"].as_str(),
            ) else {
                return false;
            };
            let valid = start >= previous && end > start && evidence.insert(id);
            previous = start;
            valid
        })
}
