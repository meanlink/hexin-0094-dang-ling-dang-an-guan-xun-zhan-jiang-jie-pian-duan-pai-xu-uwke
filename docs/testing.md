# Tests

Run `python3 -m unittest discover -v` from the project directory. The suite opens temporary stores and does not require the deployed API.

Where pytest is already available, `pytest -q` may run the same unittest-compatible suite. Deployment and the standard-library test runner require no package installation. Use `python3 -m app demo` to replay the domain example as a JSON document, and `python3 -m app demo-party` for the twelve-person booking. `tests/test_parties.py` also checks the two-desk 240-ticket latency floor and the seat-count rules.
