use super::{ExecutionTicket, StorageError, TaskStore, dispatch_in, execution_state, state};
use crate::knowledge::{Context, KnowledgeError, ProviderFailure, ProviderId, common_error};
use crate::task::{TaskEvent, TaskState};
use rusqlite::{OptionalExtension, TransactionBehavior, params};
use serde_json::Value;

impl From<rusqlite::Error> for KnowledgeError {
    fn from(error: rusqlite::Error) -> Self {
        StorageError::Database(error).into()
    }
}

impl TaskStore {
    /// Bind the source snapshot and provider to the new task in one transaction.
    pub fn submit_knowledge(
        &mut self,
        mut context: Context,
        provider: ProviderId,
    ) -> Result<i64, StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        tx.execute(
            "INSERT INTO processing_task(state,checkpoint) VALUES (?1,'knowledge_ready')",
            [TaskState::Queued],
        )?;
        let task = tx.last_insert_rowid();
        context.0["task_id"] = Value::String(task.to_string());
        let bytes = serde_json::to_vec(&context.0).expect("core-built context");
        tx.execute(
            "INSERT INTO knowledge_request(task_id,provider,context,digest) VALUES (?1,?2,?3,?4)",
            params![
                task,
                provider.name(),
                &bytes,
                blake3::hash(&bytes).as_bytes()
            ],
        )?;
        tx.commit()?;
        Ok(task)
    }

    /// Return the exact evidence snapshot that was available for citation.
    pub fn knowledge_context(&self, task: i64) -> Result<Value, StorageError> {
        let (bytes, digest): (Vec<u8>, Vec<u8>) = self
            .connection
            .query_row(
                "SELECT context,digest FROM knowledge_request WHERE task_id=?1",
                [task],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?
            .ok_or(StorageError::UnknownTask(task))?;
        if blake3::hash(&bytes).as_bytes().as_slice() != digest {
            return Err(StorageError::ResultIntegrity);
        }
        let context: Value =
            serde_json::from_slice(&bytes).map_err(|_| StorageError::ResultIntegrity)?;
        let expected_id = task.to_string();
        if context["task_id"].as_str() != Some(expected_id.as_str()) {
            return Err(StorageError::ResultIntegrity);
        }
        Ok(context)
    }

    /// Verify the persisted document against the evidence owned by this task before display.
    pub fn knowledge_result(&self, task: i64) -> Result<Option<Value>, StorageError> {
        let context = self.knowledge_context(task)?;
        self.task_result(task)?
            .map(|bytes| {
                crate::knowledge::checked_document(&bytes, &context)
                    .map_err(|_| StorageError::ResultIntegrity)
            })
            .transpose()
    }

    pub fn knowledge_error(&self, task: i64) -> Result<Option<Value>, StorageError> {
        let data: Option<Vec<u8>> = self
            .connection
            .query_row(
                "SELECT error FROM knowledge_request WHERE task_id=?1",
                [task],
                |r| r.get(0),
            )
            .optional()?
            .ok_or(StorageError::UnknownTask(task))?;
        data.map(|bytes| serde_json::from_slice(&bytes).map_err(|_| StorageError::ResultIntegrity))
            .transpose()
    }

    pub(crate) fn dispatch_knowledge(
        &mut self,
        task: i64,
        provider: ProviderId,
    ) -> Result<(ExecutionTicket, Context), KnowledgeError> {
        let context = Context(self.knowledge_context(task)?);
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let (owner, suspended): (String, bool) = tx.query_row(
            "SELECT provider,EXISTS(SELECT 1 FROM suspended_provider s WHERE s.provider=k.provider)
             FROM knowledge_request k WHERE task_id=?1",
            [task],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        if owner != provider.name() {
            return Err(KnowledgeError::WrongProvider);
        }
        if suspended {
            return Err(KnowledgeError::Suspended);
        }
        let ticket = dispatch_in(&tx, task)?;
        tx.execute(
            "UPDATE knowledge_request SET error=NULL WHERE task_id=?1",
            [task],
        )?;
        tx.commit()?;
        Ok((ticket, context))
    }

    /// Explicit operator action. Other waiting or interrupted tasks still need individual resumption.
    pub fn resume_knowledge(
        &mut self,
        task: i64,
        provider: ProviderId,
    ) -> Result<(), KnowledgeError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let owner: String = tx
            .query_row(
                "SELECT provider FROM knowledge_request WHERE task_id=?1",
                [task],
                |r| r.get(0),
            )
            .optional()?
            .ok_or(StorageError::UnknownTask(task))?;
        if owner != provider.name() {
            return Err(KnowledgeError::WrongProvider);
        }
        let next = state(&tx, task)?
            .transition(TaskEvent::Resume)
            .map_err(StorageError::from)?;
        tx.execute(
            "DELETE FROM suspended_provider WHERE provider=?1",
            [provider.name()],
        )?;
        tx.execute(
            "UPDATE processing_task SET state=?1 WHERE id=?2",
            params![next, task],
        )?;
        tx.execute(
            "UPDATE knowledge_request SET error=NULL WHERE task_id=?1",
            [task],
        )?;
        tx.commit()?;
        Ok(())
    }

    pub(crate) fn record_provider_error(
        &mut self,
        ticket: &ExecutionTicket,
        provider: ProviderId,
        error: ProviderFailure,
    ) -> Result<TaskState, StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let current = execution_state(&tx, ticket)?;
        let limited = error == ProviderFailure::RateLimit;
        if limited {
            tx.execute(
                "INSERT INTO suspended_provider(provider) VALUES (?1) ON CONFLICT DO NOTHING",
                [provider.name()],
            )?;
        }
        let event = if current == TaskState::CancelRequested {
            TaskEvent::CancellationAcknowledged
        } else if limited {
            TaskEvent::ProviderRateLimited
        } else {
            TaskEvent::Fail
        };
        let next = current.transition(event)?;
        if next != TaskState::Cancelled {
            let bytes =
                serde_json::to_vec(&common_error(ticket.task, error)).expect("core-owned error");
            tx.execute(
                "UPDATE knowledge_request SET error=?1 WHERE task_id=?2",
                params![bytes, ticket.task],
            )?;
        }
        tx.execute(
            "UPDATE processing_task SET state=?1,execution=NULL WHERE id=?2",
            params![next, ticket.task],
        )?;
        tx.commit()?;
        Ok(next)
    }
}
