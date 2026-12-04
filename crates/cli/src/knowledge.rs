mod reader;
use super::{Failure, TaskId, emit};
use clap::{Subcommand, ValueEnum};
use serde_json::{Value, json};
use std::io::{self, Read};
use std::path::Path;
use videosift_core::knowledge::LlmProvider;
use videosift_core::knowledge::{
    self, CodexProvider, Context, KnowledgeError, MAX_INPUT_BYTES, ProviderFailure, ProviderId,
};
use videosift_core::mock::MockProvider;
use videosift_core::storage::TaskStore;
use videosift_core::task::TaskState;

#[derive(Clone, Copy, ValueEnum)]
pub(super) enum Backend {
    Mock,
    Codex,
}

#[derive(Subcommand)]
pub(super) enum Command {
    /// Generate a verified local illustrated reader from the original movie and WebVTT.
    Illustrate(Box<reader::Options>),
    /// Read one UTF-8 Transcript from stdin and generate evidence-bound notes.
    Run {
        #[arg(long, value_enum, default_value = "mock")]
        provider: Backend,
        /// Explicit opt-in for the isolated real provider when it becomes available.
        #[arg(long)]
        allow_real: bool,
        #[arg(long, default_value_t = 0)]
        call_budget: u8,
    },
    /// Inspect the durable state and any stored provider error.
    Status { task_id: TaskId },
    /// Export the verified knowledge document as JSON.
    Result { task_id: TaskId },
    /// Export the source timestamp, excerpt and coverage information used by this task.
    Evidence { task_id: TaskId },
    /// Reopen Mock dispatch explicitly and retry this waiting, queued or interrupted task.
    Resume { task_id: TaskId },
    /// Cancel an idle knowledge task.
    Cancel { task_id: TaskId },
}

impl From<KnowledgeError> for Failure {
    fn from(error: KnowledgeError) -> Self {
        match error {
            KnowledgeError::Storage(e) => e.into(),
            KnowledgeError::InvalidTranscript => {
                Self::validation("Invalid, empty or oversized transcript")
            }
            KnowledgeError::WrongProvider => {
                Self::validation("Provider does not own this knowledge task")
            }
            KnowledgeError::Suspended => Self {
                code: "rate_limit",
                message: "Provider suspended; explicitly resume a knowledge task",
                recoverable: true,
                exit: 1,
            },
            KnowledgeError::Provider(e) => Self {
                code: e.code(),
                message: match e {
                    ProviderFailure::Budget => {
                        "Real calls require --allow-real and --call-budget 1"
                    }
                    ProviderFailure::Unavailable => {
                        "Codex isolation is unverified; provider unavailable"
                    }
                    ProviderFailure::Timeout => "Provider deadline expired",
                    ProviderFailure::RateLimit => {
                        "Provider rate limited; explicitly resume when ready"
                    }
                    ProviderFailure::InvalidOutput => "Provider returned invalid output",
                    ProviderFailure::InvalidEvidence => "Provider returned invalid evidence",
                },
                recoverable: e == ProviderFailure::RateLimit,
                exit: 1,
            },
        }
    }
}

fn show(store: &TaskStore, task: i64) -> Result<(), Failure> {
    let error = store.knowledge_error(task)?;
    let row = store.task(task)?;
    emit(
        json!({"event":"knowledge_task","task_id":task.to_string(),"state":row.state,
        "checkpoint":row.checkpoint,"output_ref":row.output_ref,"error":error,"token_usage":null}),
    )
}

fn attempt(store: &mut TaskStore, task: i64, provider: &impl LlmProvider) -> Result<u8, Failure> {
    let state = tokio::runtime::Builder::new_current_thread()
        .enable_time()
        .build()?
        .block_on(knowledge::execute(store, task, provider))?;
    show(store, task)?;
    Ok(if state == TaskState::Cancelled { 3 } else { 0 })
}

fn start(dir: &Path, id: &mut Option<i64>, provider: &impl LlmProvider) -> Result<u8, Failure> {
    let mut bytes = Vec::new();
    io::stdin()
        .lock()
        .take((MAX_INPUT_BYTES + 1) as u64)
        .read_to_end(&mut bytes)?;
    let context = Context::from_transcript(&bytes)?;
    let mut store = TaskStore::open(dir)?;
    let task = store.submit_knowledge(context, provider.id())?;
    *id = Some(task);
    attempt(&mut store, task, provider)
}

pub(super) fn run(dir: &Path, command: Command, id: &mut Option<i64>) -> Result<u8, Failure> {
    let task = match &command {
        Command::Illustrate(options) => return options.export(dir, id),
        Command::Run {
            provider,
            allow_real,
            call_budget,
        } => {
            return match provider {
                Backend::Codex => {
                    let provider = CodexProvider::authorize(*allow_real, *call_budget)
                        .map_err(KnowledgeError::from)?;
                    start(dir, id, &provider)
                }
                Backend::Mock if *allow_real || *call_budget != 0 => {
                    Err(Failure::validation("Mock requires a zero real-call budget"))
                }
                Backend::Mock => start(dir, id, &MockProvider),
            };
        }
        Command::Status { task_id }
        | Command::Result { task_id }
        | Command::Evidence { task_id }
        | Command::Resume { task_id }
        | Command::Cancel { task_id } => task_id.get(),
    };
    if task < 1 {
        return Err(Failure::validation("Expected a positive task ID"));
    }
    *id = Some(task);
    let mut store = TaskStore::open(dir)?;
    match command {
        Command::Status { .. } => show(&store, task)?,
        Command::Evidence { .. } => emit(store.knowledge_context(task)?)?,
        Command::Result { .. } => {
            store.knowledge_error(task)?;
            let bytes = store
                .task_result(task)?
                .ok_or(Failure::validation("Task has no completed result"))?;
            let doc: Value = serde_json::from_slice(&bytes)
                .map_err(|_| Failure::validation("Invalid stored knowledge document"))?;
            emit(doc)?;
        }
        Command::Cancel { .. } => {
            store.knowledge_error(task)?;
            store.cancel(task)?;
            show(&store, task)?;
        }
        Command::Resume { .. } => {
            store.resume_knowledge(task, ProviderId::Mock)?;
            return attempt(&mut store, task, &MockProvider);
        }
        Command::Run { .. } | Command::Illustrate(_) => unreachable!(),
    }
    Ok(0)
}
