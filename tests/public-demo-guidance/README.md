# Controlled native coverage UI fixtures

Actual Coverage.py 7.18.0 reports on the four-line local app.py.
Previous and current have 4/4 measured executable lines, but 2/2 and
1/2 branch outcomes. Reproduce using a local Python with Coverage.py:

    COVERAGE_FILE=.coverage.previous python -m coverage run --branch --include=app.py run.py both
    COVERAGE_FILE=.coverage.previous python -m coverage json -o previous.json
    COVERAGE_FILE=.coverage.previous python -m coverage lcov -o previous.info
    COVERAGE_FILE=.coverage.current python -m coverage run --branch --include=app.py run.py
    COVERAGE_FILE=.coverage.current python -m coverage json -o current.json
    COVERAGE_FILE=.coverage.current python -m coverage lcov -o current.info

Native JSON and LCOV saved bytes are retained; timestamps will differ
on a new capture. Clover and non-Clover XML are separate tiny constructed
format-selection controls, not claims of a native Clover producer.
The browser test copies previous.json under a separate name to represent
byte-identical selected files. No external reports or dependencies are
retrieved.
