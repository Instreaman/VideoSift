use super::Context;
use crate::mock::MockProvider;
use serde_json::{Value, json};
use std::future::Future;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProviderId {
    Mock,
    Codex,
}
impl ProviderId {
    pub fn name(self) -> &'static str {
        match self {
            Self::Mock => "mock",
            Self::Codex => "codex",
        }
    }
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, thiserror::Error)]
pub enum ProviderFailure {
    #[error("Provider rate limit reached; explicit resume required")]
    RateLimit,
    #[error("Provider deadline expired")]
    Timeout,
    #[error("Provider returned an invalid knowledge document")]
    InvalidOutput,
    #[error("Provider returned an unknown or inconsistent evidence reference")]
    InvalidEvidence,
    #[error("Real calls require explicit opt-in and a budget of one")]
    Budget,
    #[error("Codex tool, credential and network isolation is unverified")]
    Unavailable,
}
impl ProviderFailure {
    pub fn code(self) -> &'static str {
        match self {
            Self::RateLimit => "rate_limit",
            Self::Budget | Self::Unavailable => "configuration",
            _ => "provider",
        }
    }
}

/// Implementations must bound response bytes at their transport boundary and stop on future drop.
pub trait LlmProvider {
    fn id(&self) -> ProviderId;
    fn generate(&self, request: &Context)
    -> impl Future<Output = Result<Vec<u8>, ProviderFailure>>;
}

/// No transport can be acquired until the installed CLI has a verified isolation boundary.
pub struct CodexProvider {
    _private: (),
}
impl CodexProvider {
    pub fn authorize(opt_in: bool, call_budget: u8) -> Result<Self, ProviderFailure> {
        if !opt_in || call_budget != 1 {
            return Err(ProviderFailure::Budget);
        }
        Err(ProviderFailure::Unavailable)
    }
}
impl LlmProvider for CodexProvider {
    fn id(&self) -> ProviderId {
        ProviderId::Codex
    }
    async fn generate(&self, _: &Context) -> Result<Vec<u8>, ProviderFailure> {
        Err(ProviderFailure::Unavailable)
    }
}

impl LlmProvider for MockProvider {
    fn id(&self) -> ProviderId {
        ProviderId::Mock
    }
    async fn generate(&self, context: &Context) -> Result<Vec<u8>, ProviderFailure> {
        let request = context.as_json();
        let mut ids = Vec::new();
        let mut items = Vec::new();
        let mut notes = Vec::new();
        let mut citations = Vec::new();
        for (i, span) in request["evidence"]
            .as_array()
            .expect("core-built request")
            .iter()
            .enumerate()
        {
            let id = format!("item_{}", i + 1);
            let text = span["text"].as_str().expect("validated evidence");
            ids.push(&span["evidence_id"]);
            citations.push(
                json!({"evidence_id":span["evidence_id"],"start_ms":span["start_ms"],
                "end_ms":span["end_ms"],"quote":text}),
            );
            items.push(json!({"knowledge_item_id":id,"text":text,"origin":"video","evidence_ids":[span["evidence_id"]],
                "confidence":span["confidence"],"uncertainty":null}));
            let mut note = study_note(text);
            note["knowledge_item_id"] = json!(id);
            notes.push(note);
        }
        Ok(serde_json::to_vec(
            &json!({"schema_version":"1.0.0","summary":{"protocol_version":"0.1.0",
            "task_id":request["task_id"],"video_id":request["video_id"],"title":"来源证据摘录",
            "evidence_ids":ids,"items":items},"notes":notes,"citations":citations}),
        )
        .expect("Mock generates JSON"))
    }
}

// Synthetic tagged source lines exercise each note type without inferring facts.
fn study_note(text: &str) -> Value {
    if let Some((tag, body)) = text.split_once('：') {
        let body = body.trim();
        if !body.is_empty() {
            match tag {
                "公式" => return json!({"kind":"formula","expression":body}),
                "代码" => return json!({"kind":"code","code":body}),
                "命令" => return json!({"kind":"command","command":body}),
                "步骤" => return json!({"kind":"step","instruction":body}),
                "术语" => {
                    if let Some((term, full)) = body.split_once('=')
                        && !term.trim().is_empty()
                        && !full.trim().is_empty()
                    {
                        return json!({"kind":"term","term":term.trim(),"full_name":full.trim()});
                    }
                }
                _ => {}
            }
        }
    }
    json!({"kind":"review_question","question":"这一段原文记录了什么？","answer":text})
}
