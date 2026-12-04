//! Evidence-bound knowledge generation. Providers receive only the budgeted request.
mod context;
mod provider;
pub mod reader;

pub use context::{Context, MAX_INPUT_BYTES};
pub use provider::{CodexProvider, LlmProvider, ProviderFailure, ProviderId};

use crate::storage::{StorageError, TaskStore};
use crate::task::TaskState;
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;
use std::time::Duration;

pub const MAX_REPLY_BYTES: usize = 256 * 1024;
static DOCUMENT: LazyLock<jsonschema::Validator> = LazyLock::new(|| {
    crate::contracts::validator("https://videosift.local/contracts/v1/knowledge.schema.json")
});

#[derive(Debug, thiserror::Error)]
pub enum KnowledgeError {
    #[error(transparent)]
    Storage(#[from] StorageError),
    #[error(transparent)]
    Provider(#[from] ProviderFailure),
    #[error("Invalid or oversized transcript, or no usable evidence")]
    InvalidTranscript,
    #[error("Provider dispatch is paused until explicit resumption")]
    Suspended,
    #[error("Provider does not own this knowledge task")]
    WrongProvider,
}

pub(crate) fn checked_document(bytes: &[u8], request: &Value) -> Result<Value, ProviderFailure> {
    if bytes.len() > MAX_REPLY_BYTES {
        return Err(ProviderFailure::InvalidOutput);
    }
    let doc: Value = serde_json::from_slice(bytes).map_err(|_| ProviderFailure::InvalidOutput)?;
    let summary = &doc["summary"];
    if !DOCUMENT.is_valid(&doc)
        || summary["task_id"] != request["task_id"]
        || summary["video_id"] != request["video_id"]
    {
        return Err(ProviderFailure::InvalidOutput);
    }
    let evidence: HashMap<_, _> = request["evidence"]
        .as_array()
        .expect("owned request")
        .iter()
        .map(|e| (e["evidence_id"].as_str().expect("validated ID"), e))
        .collect();
    let declared: HashSet<_> = summary["evidence_ids"]
        .as_array()
        .expect("validated array")
        .iter()
        .map(|id| id.as_str().expect("validated ID"))
        .collect();
    let mut items = HashSet::new();
    let mut cited = HashSet::new();
    for citation in doc["citations"].as_array().expect("validated array") {
        let id = citation["evidence_id"].as_str().expect("validated ID");
        let span = evidence.get(id).ok_or(ProviderFailure::InvalidEvidence)?;
        if !cited.insert(id)
            // Both schemas bound integer milliseconds to the exact JSON number range.
            || span["start_ms"].as_f64() != citation["start_ms"].as_f64()
            || span["end_ms"].as_f64() != citation["end_ms"].as_f64()
            || !span["text"]
                .as_str()
                .expect("validated text")
                .contains(citation["quote"].as_str().expect("validated quote"))
        {
            return Err(ProviderFailure::InvalidEvidence);
        }
    }
    if declared != cited {
        return Err(ProviderFailure::InvalidEvidence);
    }
    for item in summary["items"].as_array().expect("validated array") {
        if !items.insert(item["knowledge_item_id"].as_str().expect("validated ID"))
            || !item["evidence_ids"]
                .as_array()
                .expect("validated array")
                .iter()
                .all(|id| declared.contains(id.as_str().expect("validated ID")))
        {
            return Err(ProviderFailure::InvalidEvidence);
        }
    }
    if !doc["notes"]
        .as_array()
        .expect("validated array")
        .iter()
        .all(|note| items.contains(note["knowledge_item_id"].as_str().expect("validated ID")))
    {
        return Err(ProviderFailure::InvalidEvidence);
    }
    Ok(doc)
}

/// Execute one attempt. A provider error is persisted before it is reported to the caller.
pub async fn execute(
    store: &mut TaskStore,
    task: i64,
    provider: &impl LlmProvider,
) -> Result<TaskState, KnowledgeError> {
    let mut cancellations = store.cancellation_events();
    let (ticket, request) = store.dispatch_knowledge(task, provider.id())?;
    let attempt = {
        let response = tokio::time::timeout(Duration::from_secs(30), provider.generate(&request));
        tokio::pin!(response);
        loop {
            tokio::select! {
                biased;
                // A known quota response still closes the provider gate when cancellation wins.
                result = &mut response => break Some(result.unwrap_or(Err(ProviderFailure::Timeout))),
                _ = cancellations.changed() => {
                    if store.task(task)?.state == TaskState::CancelRequested {
                        break None;
                    }
                }
            }
        }
    };
    let Some(reply) = attempt else {
        store.acknowledge_cancel(&ticket)?;
        return Ok(TaskState::Cancelled);
    };
    match reply.and_then(|bytes| checked_document(&bytes, request.as_json())) {
        Ok(document) => {
            let result = serde_json::to_vec(&document).expect("validated JSON");
            match store.complete(&ticket, "knowledge_complete", &result) {
                Err(StorageError::Transition(error))
                    if error.state == TaskState::CancelRequested =>
                {
                    store.acknowledge_cancel(&ticket)?;
                    return Ok(TaskState::Cancelled);
                }
                other => other?,
            }
        }
        Err(error) => {
            let state = store.record_provider_error(&ticket, provider.id(), error)?;
            if state == TaskState::Cancelled {
                return Ok(state);
            }
            return Err(error.into());
        }
    }
    Ok(TaskState::Succeeded)
}

pub(crate) fn common_error(task: i64, error: ProviderFailure) -> Value {
    json!({"protocol_version":"0.1.0","task_id":task.to_string(),"code":error.code(),
        "message":error.to_string(),"recoverable":error == ProviderFailure::RateLimit})
}
