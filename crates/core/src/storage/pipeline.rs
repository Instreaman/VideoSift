use super::{ExecutionTicket, StorageError, TaskStore, dispatch_in, execution_state, settle_in};
use crate::knowledge::Context;
use crate::pipeline::{Mode, Source};
use crate::task::{TaskEvent, TaskState};
use rusqlite::{OptionalExtension, TransactionBehavior, params};
use serde_json::{Value, json};

impl TaskStore {
    pub fn enqueue_pipeline(
        &mut self,
        source: &Source,
        mode: Mode,
        paused: bool,
    ) -> Result<i64, StorageError> {
        let bytes = serde_json::to_vec(source).map_err(|_| StorageError::InvalidReference)?;
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let state = if paused {
            TaskState::Paused
        } else {
            TaskState::Queued
        };
        tx.execute(
            "INSERT INTO processing_task(state,checkpoint) VALUES (?1,'resolve')",
            [state],
        )?;
        let id = tx.last_insert_rowid();
        tx.execute(
            "INSERT INTO pipeline_task(task_id,source,video_id,mode) VALUES (?1,?2,?3,?4)",
            params![id, bytes, source.video_id(), mode.name()],
        )?;
        tx.commit()?;
        Ok(id)
    }

    pub(crate) fn next_pipeline(&self) -> Result<Option<i64>, StorageError> {
        Ok(self
            .connection
            .query_row(
                "SELECT p.task_id FROM pipeline_task p JOIN processing_task t ON t.id=p.task_id
            WHERE t.state='queued' ORDER BY t.id LIMIT 1",
                [],
                |r| r.get(0),
            )
            .optional()?)
    }

    pub(crate) fn begin_pipeline(
        &mut self,
        id: i64,
    ) -> Result<(ExecutionTicket, Source, Mode), StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let (bytes, mode): (Vec<u8>, String) = tx.query_row(
            "UPDATE pipeline_task SET attempts=attempts+1,error=NULL WHERE task_id=?1
            RETURNING source,mode",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        let source = serde_json::from_slice(&bytes).map_err(|_| StorageError::ResultIntegrity)?;
        let mode = mode.parse().map_err(|_| StorageError::ResultIntegrity)?;
        let ticket = dispatch_in(&tx, id)?;
        tx.commit()?;
        Ok((ticket, source, mode))
    }

    pub fn pipeline_status(&self, id: i64) -> Result<Value, StorageError> {
        let (state, stage, video, mode, attempt, error): (
            TaskState,
            String,
            String,
            String,
            i64,
            Option<Vec<u8>>,
        ) = self
            .connection
            .query_row(
                "SELECT t.state,t.checkpoint,p.video_id,p.mode,max(p.attempts,1),p.error
             FROM pipeline_task p JOIN processing_task t ON t.id=p.task_id WHERE p.task_id=?1",
                [id],
                |r| {
                    Ok((
                        r.get(0)?,
                        r.get(1)?,
                        r.get(2)?,
                        r.get(3)?,
                        r.get(4)?,
                        r.get(5)?,
                    ))
                },
            )
            .optional()?
            .ok_or(StorageError::UnknownTask(id))?;
        let error: Option<Value> = error
            .map(|v| serde_json::from_slice(&v))
            .transpose()
            .map_err(|_| StorageError::ResultIntegrity)?;
        Ok(
            json!({"protocol_version":"0.1.0","task_id":id.to_string(),"video_id":video,"mode":mode,"state":state,
            "stage":stage,"attempt":attempt,"error":error}),
        )
    }

    pub(crate) fn pipeline_control(
        &mut self,
        id: i64,
        method: &str,
    ) -> Result<Value, StorageError> {
        let status = self.pipeline_status(id)?;
        match method {
            "task.pause" => {
                self.pause(id)?;
            }
            "task.cancel" => {
                self.cancel(id)?;
            }
            "task.resume" => {
                if status["attempt"] == 100
                    && matches!(
                        self.task(id)?.state,
                        TaskState::Paused | TaskState::Interrupted
                    )
                {
                    return Err(StorageError::InvalidReference);
                }
                self.resume(id)?;
            }
            "task.get" => return Ok(status),
            _ => return Err(StorageError::InvalidReference),
        }
        self.pipeline_status(id)
    }

    pub(crate) fn fail_pipeline(
        &mut self,
        ticket: &ExecutionTicket,
        code: &str,
        message: &str,
    ) -> Result<(), StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        if execution_state(&tx, ticket)? == TaskState::CancelRequested {
            settle_in(&tx, ticket, TaskEvent::CancellationAcknowledged, None, None)?;
        } else {
            let data = json!({"protocol_version":"0.1.0","task_id":ticket.task.to_string(),"code":code,"message":message,"recoverable":false});
            tx.execute(
                "UPDATE pipeline_task SET error=?2 WHERE task_id=?1",
                params![
                    ticket.task,
                    serde_json::to_vec(&data).expect("error object")
                ],
            )?;
            settle_in(&tx, ticket, TaskEvent::Fail, None, None)?;
        }
        tx.commit()?;
        Ok(())
    }

    pub(crate) fn publish_pipeline(
        &mut self,
        ticket: &ExecutionTicket,
        context: &Context,
        result: &[u8],
    ) -> Result<(), StorageError> {
        let tx = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let source = serde_json::to_vec(context.as_json()).expect("core context");
        tx.execute("INSERT INTO knowledge_request(task_id,provider,context,digest) VALUES (?1,'mock',?2,?3)",
            params![ticket.task,&source,blake3::hash(&source).as_bytes()])?;
        settle_in(
            &tx,
            ticket,
            TaskEvent::Complete,
            Some("export"),
            Some(result),
        )?;
        tx.commit()?;
        Ok(())
    }
}
