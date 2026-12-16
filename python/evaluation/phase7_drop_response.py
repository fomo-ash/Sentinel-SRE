"""Interrupt a human-operated CLI resume after the loopback mock commits."""

import os
import sys
from functools import partial

import httpx

from sentinel import cli


class DropCommittedResponse(httpx.HTTPTransport):
    def handle_request(self, request):
        response = super().handle_request(request)
        if request.method == "POST" and response.status_code == 201:
            print(
                "Mock commit succeeded. Interrupting before receipt capture.",
                flush=True,
            )
            os._exit(77)
        return response


if __name__ == "__main__":
    if "--resume-thread" not in sys.argv:
        raise SystemExit("Use the fault harness only to resume a pending local review.")
    cli.HTTPRemediationClient = partial(
        cli.HTTPRemediationClient, transport=DropCommittedResponse(trust_env=False)
    )
    raise SystemExit(cli.main())
