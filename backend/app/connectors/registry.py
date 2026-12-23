"""Entry points used by the pipeline: read an uploaded file or pull from an API."""
from __future__ import annotations

from app.connectors import files  # noqa: F401  (registers parsers)
from app.connectors.base import ConnectorError, Record, parse_file, supported_extensions
from app.connectors.rest import ClientFactory, pull_paginated

__all__ = ["ConnectorError", "Record", "parse_file", "pull_paginated", "supported_extensions", "ClientFactory"]
