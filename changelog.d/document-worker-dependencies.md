## Document worker dependencies match the tested versions (2026-12-14)

**Documents** · The document worker now uses the same Markdown, PDF and OCR library versions as the test suite.

The worker and its OCR model build stage both use ONNX Runtime 1.32.0 and packaging 26.4. The build stage also updates filelock to 4.4.1.
