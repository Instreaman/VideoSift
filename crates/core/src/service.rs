//! Current-user desktop endpoint. Connections negotiate the existing JSONL contract.
#[cfg(unix)]
mod unix;
#[cfg(windows)]
mod windows;
#[cfg(unix)]
use unix::Endpoint;
#[cfg(windows)]
use windows::Endpoint;

use crate::pipeline::{self, Tools};
use crate::storage::{StorageError, TaskStore};
use serde_json::{Value, json};
use std::{cell::RefCell, collections::HashSet, io, rc::Rc, sync::LazyLock, time::Duration};
use tokio::io::{AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, BufReader};
use tokio::sync::{Semaphore, watch};
use tokio::time::{Instant, timeout, timeout_at};

const METHODS: [&str; 4] = ["task.get", "task.pause", "task.cancel", "task.resume"];
const LIMIT: u64 = 1_048_576;
static RPC: LazyLock<jsonschema::Validator> = LazyLock::new(|| {
    crate::contracts::validator("https://videosift.local/contracts/v0.1/rpc.schema.json")
});
type Active = Rc<RefCell<Option<(i64, watch::Sender<bool>)>>>;

/// Run the service on a current-thread runtime. A single execution slot bounds media and model use.
pub async fn serve(store: TaskStore, tools: Tools) -> Result<(), StorageError> {
    let endpoint = Endpoint::bind()?;
    let active: Active = Rc::default();
    let slots = std::sync::Arc::new(Semaphore::new(8));
    let owner = store.writer()?;
    async fn work(mut owner: TaskStore, tools: Tools, active: Active) -> Result<(), StorageError> {
        loop {
            if let Some(id) = owner.next_pipeline()? {
                let (tx, rx) = watch::channel(false);
                *active.borrow_mut() = Some((id, tx));
                let result = pipeline::execute(&mut owner, id, &tools, rx).await;
                active.borrow_mut().take();
                result?;
            } else {
                tokio::time::sleep(Duration::from_millis(100)).await;
            }
        }
    }
    async fn listen(
        mut endpoint: Endpoint,
        store: TaskStore,
        slots: std::sync::Arc<Semaphore>,
        active: Active,
    ) -> Result<(), StorageError> {
        loop {
            let permit = slots.clone().acquire_owned().await.expect("open semaphore");
            let stream = endpoint.accept().await?;
            let db = store.writer()?;
            let active = active.clone();
            let until = Instant::now() + Duration::from_secs(5);
            tokio::task::spawn_local(async move {
                let _permit = permit;
                let _ = session(stream, db, active, until).await;
            });
        }
    }
    tokio::try_join!(
        work(owner, tools, active.clone()),
        listen(endpoint, store, slots, active)
    )?;
    Ok(())
}

fn standard(id: &Value, code: i32, message: &str) -> Value {
    json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":message}})
}

fn rejection(id: &Value, task: &Value, code: i32, kind: &str, message: &str) -> Value {
    json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":message,"data":{
        "protocol_version":"0.1.0","task_id":task,"code":kind,"message":message,"recoverable":false}}})
}

async fn session<S: AsyncRead + AsyncWrite + Unpin>(
    stream: S,
    mut db: TaskStore,
    active: Active,
    handshake_deadline: Instant,
) -> io::Result<()> {
    let mut stream = BufReader::new(stream);
    let mut negotiated = None::<Vec<&str>>;
    let mut ids = HashSet::new();
    for _ in 0..128 {
        let until = if negotiated.is_none() {
            handshake_deadline
        } else {
            Instant::now() + Duration::from_secs(10)
        };
        let mut line = Vec::new();
        timeout_at(
            until,
            (&mut stream).take(LIMIT).read_until(b'\n', &mut line),
        )
        .await??;
        if line.last() != Some(&b'\n') {
            break;
        }
        let input = serde_json::from_slice::<Value>(&line);
        let mut close = false;
        let result = match input {
            Err(_) => {
                close = true;
                standard(&Value::Null, -32700, "Invalid JSON")
            }
            Ok(req) => {
                let id = &req["id"];
                let method = req["method"].as_str().unwrap_or("");
                let params = &req["params"];
                let valid_id = id.as_str().is_some_and(|s| {
                    !s.is_empty()
                        && s.len() <= 128
                        && s.bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
                });
                if method == "system.handshake"
                    && valid_id
                    && params["protocol_version"].is_string()
                    && params["protocol_version"] != "0.1.0"
                {
                    close = true;
                    let mut mismatch = rejection(
                        id,
                        &Value::Null,
                        1009,
                        "configuration",
                        "Incompatible protocol version",
                    );
                    mismatch["error"]["data"]["details"] =
                        json!({"reason":"protocol_version_mismatch"});
                    mismatch
                } else if !RPC.is_valid(&req) || method.is_empty() {
                    standard(
                        if valid_id { id } else { &Value::Null },
                        -32600,
                        "Invalid request",
                    )
                } else if !valid_id {
                    continue;
                } else if !ids.insert(id.as_str().unwrap().to_owned()) {
                    standard(id, -32600, "Duplicate request ID")
                } else if method == "system.handshake"
                    && negotiated.is_none()
                    && matches!(params["client_name"].as_str(), Some("desktop" | "cli"))
                {
                    let requested = params["capabilities"].as_array().unwrap();
                    let caps: Vec<_> = METHODS
                        .into_iter()
                        .filter(|m| requested.iter().any(|s| s == m))
                        .collect();
                    let result = json!({"jsonrpc":"2.0","id":id,"result":{"server_name":"core","protocol_version":"0.1.0","task_id":null,"capabilities":caps}});
                    negotiated = Some(caps);
                    result
                } else if !negotiated
                    .as_ref()
                    .is_some_and(|caps| caps.contains(&method))
                {
                    standard(id, -32601, "Method unavailable")
                } else {
                    let task = &params["task_id"];
                    let parsed = task.as_str().and_then(|s| {
                        s.parse::<i64>()
                            .ok()
                            .filter(|n| *n > 0 && n.to_string() == s)
                    });
                    match parsed
                        .ok_or(StorageError::InvalidReference)
                        .and_then(|n| db.pipeline_control(n, method))
                    {
                        Ok(status) => {
                            if method == "task.cancel"
                                && let Some((current, signal)) = &*active.borrow()
                                && Some(*current) == parsed
                            {
                                signal.send_replace(true);
                            }
                            json!({"jsonrpc":"2.0","id":id,"result":status})
                        }
                        Err(
                            StorageError::InvalidReference
                            | StorageError::Transition(_)
                            | StorageError::UnknownTask(_),
                        ) => rejection(id, task, 1000, "validation", "Invalid task or transition"),
                        Err(_) => rejection(id, task, 1008, "storage", "Task store unavailable"),
                    }
                }
            }
        };
        let mut bytes = serde_json::to_vec(&result)?;
        bytes.push(b'\n');
        timeout(Duration::from_secs(5), stream.get_mut().write_all(&bytes)).await??;
        if close {
            break;
        }
    }
    Ok(())
}
