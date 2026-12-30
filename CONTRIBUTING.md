# Contributing

Install Python 3.12, uv and Node.js 22 or 24 with npm. Use a fresh checkout.

```sh
python forge.py install
python forge.py test
```

Run the backend static checks from the backend folder with `uv run --no-sync ruff check app scripts tests` and `uv run --no-sync mypy --python-version 3.12 app scripts`.

Keep tests offline. Use temporary paths, synthetic fixtures and fake provider clients. Document intentional OpenAPI changes and update both frozen contract checks. Verify that repeatable adapters produce identical pixels after restart. Include the origin and redistribution terms of new assets.
