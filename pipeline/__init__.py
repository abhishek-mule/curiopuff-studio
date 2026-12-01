"""CurioPuff production pipeline.

Three planes, strictly separated:

* **Content**  — the AutoMake studio renders. It never sees credentials.
* **Control**  — this package decides *what* happens next (manifest, states).
* **Trust**    — hashes, approvals and the ledger decide *whether* it may happen.

Nothing in this package publishes or uploads unless a gate has passed and an
exact approval phrase is bound to the exact bytes on disk.
"""

__all__ = ["__version__"]

__version__ = "2.0.0"
