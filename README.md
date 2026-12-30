![Model on Demand](assets/cover.svg)

# Model on Demand

**Start a local model server for one job. Stop it when the job ends.** Submit a single prompt or a short batch. The launcher waits for the server to become ready, sends each prompt in order and closes the child before it prints the results.

**[Download ZIP](../../releases/download/v1.0.0/model-on-demand-1.0.0.zip)** &nbsp; · &nbsp; [SHA-256](../../releases/download/v1.0.0/SHA256SUMS.txt) &nbsp; · &nbsp; [Release notes](../../releases/tag/v1.0.0)

**Python standard library** · **Loopback only** · **No background service to install**

## Do you need a model running all day?

A teacher has three separate lesson descriptions to summarize. Send them as a list. The server starts once, each description gets a fresh chat, and the three replies come back in the same order. The launcher then shuts down its server.

- **End-of-day summaries** — Process a small stack of notes in one session, then free the computer for a different workload.
- **Repeatable comparisons** — Try two versions of a prompt in separate chats so the first answer cannot influence the second.

> [!TIP]
> Run `python demand.py demo`. Look for `requests` equal to 2 and `stopped` equal to true in the result.

The demo uses an echo server. Real answers require your own compatible server executable and model file.

## Run a caption job before starting a video export

If you start a local model by hand, you have to wait until it is ready, submit work and remember to stop it. A failed request can leave the server running through the next job.

**Worked example** — Queue two short caption requests based on descriptions of a fictional museum exhibit. First use the bundled demo to check the start and stop sequence. For a real run, supply your own local server and model. Check that the response reports two requests, two answers in the original order and `stopped` set to true. A reply cut short by a token limit should cause an error.

**What you gain** — The next step in your workflow can wait for a clean shutdown and a complete batch before starting the export.

**When to keep it simple** — For continuous chat, a persistent server avoids repeated startup time.

[Compare related tools](../../../genesis-suite/blob/codex/initial-release/TOOLS.md) · [Test against your current workflow](../../../genesis-suite/blob/codex/initial-release/WORKFLOWS.md)

## Try it without a model

Use Python 3.10 or newer. Keep `demand.py` and `mock_server.py` together for the demo.

```sh
python demand.py demo
```

```json
{"answers": ["mock first", "mock second"], "requests": 2, "stopped": true, "demo": true}
```

The demo starts one small local echo server for two requests. It exercises the process lifecycle without performing inference. Running `python demand.py` with no subcommand shows usage and starts nothing.

## Connect your own server

You supply a trusted, compatible executable and a local model file. Only `demand.py` is needed in this mode. Substitute your paths for the placeholders.

```sh
echo '["Summarize photosynthesis in one sentence.", "Give an example of a seed dispersal method."]' | python demand.py run --server ./server --model ./model.gguf
```

For one request, pass a one-item array. Each prompt starts a separate chat. Only the server process is reused. Results follow the input order.

| Option | Default | Purpose |
| --- | --- | --- |
| `--startup` | 90 seconds | How long to wait for a healthy server |
| `--timeout` | 120 seconds | Inactivity timeout for a chat request |
| `--tokens` | 256 | Maximum output tokens per response |

Supply a UTF-8 JSON array of 1 to 32 nonempty strings. The input limit is 1 MiB overall and 16 KiB per prompt. Each HTTP response must fit in 1 MiB. A truncated completion, unexpected tool call, failed request or invalid response stops the batch with a nonzero exit. Results are returned only when all requests succeed.

## Server contract

The launcher passes these arguments to the supplied executable.

```text
--model MODEL_FILE --host 127.0.0.1 --port PORT --alias local --offline
```

- The executable must stay in the foreground, listen on the assigned loopback port itself and honor offline mode. Use a standalone local server that requires no authentication. Wrapper scripts, background services and servers that hand off the listening socket to another process are unsupported.
- `GET /health` must return HTTP 200 with `{"status":"ok"}` when ready. HTTP 503 signals that startup is still in progress.
- `POST /v1/chat/completions` receives a nonstreaming request with the model alias `local`, one user message and `max_tokens`. The first choice must have `finish_reason` equal to `stop` and a nonempty text value in `message.content`.

## What the launcher checks

Before sending data over a new connection, it verifies the listener against its own child’s process ID and loopback address. A mismatch stops the attempt. It never searches for an existing model to restart or terminate.

Cleanup targets the child process on completion, errors and ordinary keyboard interruption. A watchdog bounds the batch by the startup budget plus one request budget per prompt and one second of margin. A forced shutdown of the launcher itself can prevent cleanup.

**Use trusted executables and local files.** The server inherits the environment and permissions of the calling account. The launcher controls its own HTTP destination only. It cannot restrict network traffic, prevent logging by the server or manage detached descendants. Other processes on your machine may be able to reach the temporary listener. Avoid confidential prompts on shared systems.

## Verify locally

```sh
python -B -m unittest -v test_demand
```

The tests include ordered batches, startup and request timeouts, incomplete responses, listener ownership, an unrelated listener and keyboard interruption. They use local synthetic data. The Windows path uses the IPv4 TCP owner table. The Linux path requires readable process and socket metadata under `/proc`. Other platforms stop before launch.

The mock suite was run on Windows. No model, weights, tuning profile or hardware benchmark is included.
