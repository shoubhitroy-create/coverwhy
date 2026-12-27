# Actual native checker reports on controlled fixture files

Pinned Python producers installed into an isolated directory. Commands ran only on the self-authored three-line x.py, with no user repository configuration. Checkstyle ran on Example.java using a self-authored minimal configuration.

```
python -m pycodestyle x.py > pycodestyle.txt
python -m pyflakes x.py > pyflakes.txt
python -m flake8 --isolated x.py > flake8.txt
python -m pylint --disable=all --enable=undefined-variable,invalid-name --output-format=json x.py > pylint.json
java -jar checkstyle-10.21.4-all.jar -c rules.xml -f xml Example.java > checkstyle.xml
```

Versions: pycodestyle 2.12.1, Pyflakes 3.2.0, Flake8 7.1.1, Pylint 3.3.4, Checkstyle 10.21.4. Commands emitted findings (nonzero diagnostic exits). The Checkstyle JAR came from its [official tagged release](https://github.com/checkstyle/checkstyle/releases/tag/checkstyle-10.21.4), SHA-256 `3c1d94d6ecc83e02dff587c9ba5b6b4ec4fec38c7a958eb587efec9b28e2f318`. No dependency is added to CoverWhy; users supply saved output. The native Checkstyle report retains its actual disposable absolute producer path; test replay uses the explicit report-root string rather than rewriting it. The checked-in patch contents are controlled comparisons for each fixture, not upstream changes. No production source code or external repo was executed.

Additional captured native producer dialects:

```
python -m pylint --disable=all --enable=undefined-variable,invalid-name --output-format=json2 x.py > pylint-json2.json
python -m pylint --disable=all --enable=undefined-variable,invalid-name --reports=n --score=n --msg-template='{path}:{line}: [{msg_id}({symbol}), {obj}] {msg}' x.py > pylint-parseable.txt
java -jar checkstyle-10.21.4-all.jar -c rules.xml -f plain Example.java > checkstyle.txt
java -jar checkstyle-10.21.4-all.jar -c line-rules.xml -f plain Example.java > checkstyle-line.txt
clang-format --dry-run --Werror --style=LLVM --ferror-limit=0 tiny.cpp 2> clang-format.txt
```

Actual native LLVM clang-format binary version 19.1.7 from the separately maintained pinned [PyPI binary distribution](https://pypi.org/project/clang-format/19.1.7/), not an official LLVM binary download; no source execution, no in-place formatting. All reports retained verbatim. Checkstyle plain LineLength warnings have no reported column, and the adapter preserves that absence.
