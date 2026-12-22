"""Registry for selecting the appropriate version-aware export parser adapter."""

from pathlib import Path

from app.services.parsing.base import ExportParserAdapter
from app.services.parsing.synthetic_xamn_adapter import SyntheticXamnJsonAdapter
from app.services.parsing.xamn_extended_xml_adapter import XamnExtendedXmlAdapter


class ParserAdapterRegistry:
    """Selects a matching ExportParserAdapter for an extraction path."""

    def __init__(self) -> None:
        self._adapters: list[ExportParserAdapter] = [
            XamnExtendedXmlAdapter(),
            SyntheticXamnJsonAdapter(),
        ]

    def register(self, adapter: ExportParserAdapter) -> None:
        """Register an additional parser adapter."""
        self._adapters.insert(0, adapter)

    def resolve(self, root_path: Path) -> ExportParserAdapter | None:
        """Return the first adapter capable of parsing root_path, or None."""
        for adapter in self._adapters:
            if adapter.can_parse(root_path):
                return adapter
        return None
