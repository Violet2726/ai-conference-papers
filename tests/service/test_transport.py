"""Exercise TCP connection lifetime and ambiguous disconnects on a private HTTP/1.1 server."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from pydantic import SecretStr

from scisvc.errors import ServiceError
from scisvc.provider.gateway import ModelGateway
from scisvc.provider.profile import ProviderInput


@contextmanager
def endpoint(*, drop_on=None):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.client_address, self.path))
            if len(requests) == drop_on:
                # The operation has been accepted. Close before sending the response.
                self.close_connection = True
                return
            body = (
                b'{"choices":[{"message":{"content":"ok"},"finish_reason":"stop"}],'
                b'"usage":{"prompt_tokens":20,"completion_tokens":5}}'
            )
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield (
                ProviderInput(
                    model="test",
                    base_url=f"http://127.0.0.1:{server.server_port}/v1",
                    api_key=SecretStr(""),
                    timeout_seconds=5,
                ),
                requests,
            )
        finally:
            server.shutdown()
            worker.join(2)


def complete(gateway):
    return gateway.complete(
        [{"role": "user", "content": "Synthetic example"}], request_kind="paragraph_batch"
    )[0]


def test_only_one_connection_per_active_gateway():
    with endpoint() as (provider, requests):
        for _ in range(2):
            with ModelGateway(provider) as gateway:
                for _ in range(4):
                    assert complete(gateway) == "ok"
        assert len(requests) == 8
        assert len(set(requests[:4])) == len(set(requests[4:])) == 1
        assert requests[0][0] != requests[4][0]
        assert all(path == "/v1/chat/completions" for _, path in requests)


def test_connection_interrupted_after_acceptance_does_not_replay():
    with endpoint(drop_on=2) as (provider, requests), ModelGateway(provider) as gateway:
        assert complete(gateway) == "ok"
        with pytest.raises(ServiceError) as error:
            complete(gateway)
        assert error.value.code == "PROVIDER_UNREACHABLE"
        assert len(requests) == 2
