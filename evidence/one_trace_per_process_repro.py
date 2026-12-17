# sentry-sdk 3.1.0, no web framework: two separate conversations in one process share one trace.
# Run: python one_trace_per_process_repro.py            -> same trace_id twice
#      python one_trace_per_process_repro.py new_trace  -> one trace_id per conversation
import sys
import sentry_sdk
from sentry_sdk.transport import Transport

class Print(Transport):  # in-memory transport: prints spans, sends nothing
    def capture_envelope(self, envelope):
        for item in envelope.items:
            for span in (item.payload.json or {}).get("items", []):
                print(span["name"], span["trace_id"])

sentry_sdk.init(dsn="https://public@example.invalid/1", transport=Print, traces_sample_rate=1.0)
for conversation in ("conversation-a", "conversation-b"):
    if sys.argv[1:] == ["new_trace"]:
        sentry_sdk.new_trace()
    with sentry_sdk.start_span(name=f"invoke_agent {conversation}"):
        pass
sentry_sdk.flush()
