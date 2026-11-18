"""LangChain's standard sandbox tests: the bar for an integration listing."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from convox_sandbox import Convox
from deepagents.backends.protocol import SandboxBackendProtocol
from langchain_tests.integration_tests import SandboxIntegrationTests

from langchain_convox import ConvoxSandbox

pytestmark = pytest.mark.integration


class TestConvoxSandboxStandard(SandboxIntegrationTests):
    @pytest.fixture(scope="class")
    def sandbox(self, convox_client: Convox) -> Iterator[SandboxBackendProtocol]:
        sb = convox_client.create(timeout=300)
        try:
            yield ConvoxSandbox(sandbox=sb)
        finally:
            sb.delete()
