# Unit Lab data collector

This repository collects sports odds every 15 minutes with the SharpAPI odds endpoint.

It writes:

- `latest.json`: the latest odds response and collection time
- `sharpapi_raw.json`: the unmodified response body as JSON
- `history/YYYY-MM-DD.csv`: changed values from the latest snapshot
- `status.json`: the result of the most recent collection run

## Setup

1. Create a public GitHub repository.
2. Add `collect.py` to the repository.
3. Add `.github/workflows/snapshot.yml`.
4. In **Settings -> Secrets and variables -> Actions**, create a repository secret named `SHARPAPI_KEY`.
5. Run the `snapshot` workflow once.

The GitHub Actions workflow collects odds every 15 minutes. It will fail loudly if SharpAPI is unavailable or the response cannot be parsed.

## Manual run

```bash
SHARPAPI_KEY='your-key' python3 collect.py
```

The key should remain in a GitHub Actions secret or an environment variable. It should never be committed to this repository.
