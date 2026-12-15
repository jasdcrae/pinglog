# Contributing

Start with a small reproducible scenario. Use documentation IP ranges, generated measurements and fictional hostnames. Keep private captures, topology, logs, topics and personal configuration out of Git. Configure your GitHub noreply address for both author and committer.

Use Python 3.12 in a virtual environment. Install Linux Pango and Cairo libraries for PDF tests. Then run the following from the project root.

```sh
python -m pip install --require-hashes -r web/requirements.txt -r dev.lock
ruff check .
ruff format --check .
python -m pytest
python scripts/privacy.py
```

Check staged changes for sensitive information before committing. The privacy script checks tracked filenames, commit email domains and common credential patterns in committed patches. Supplement it with redacted Gitleaks and manual review. Run scripts/smoke.sh only in a disposable, clean Docker environment. It starts services, sends monitoring traffic and writes a test marker to the project volume.

Regenerate dependency locks with uv pip compile --universal --generate-hashes --no-header using web/requirements.in or requirements-dev.txt as input. Keep chart dependencies local and retain notices.
