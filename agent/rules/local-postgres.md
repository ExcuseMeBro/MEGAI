# Local PostgreSQL-compatible development

- For local PostgreSQL-compatible development and exploratory tests, use pgrust first in an isolated Kiri container, with a pinned image and disposable synthetic data. Verify the required SQL features, extensions and migrations before relying on the result. If the project or a frozen acceptance/CI gate requires a specific PostgreSQL engine or version, run that gate on the required PostgreSQL version; pgrust is an additional compatibility check, never a replacement for a required gate. Do not use it for production or existing data.
