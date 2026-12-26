# Environment evidence demo (synthetic)

These saved descriptors are synthetic, intentionally different Linux/Windows runtime examples, **not native Windows or Linux measurement files**. The declaration uses fictional digest values and a user-asserted tool version. The requirements are simple explicit predicates, not package metadata.

From the trusted source checkout:

```sh
python -B -m coverwhy_environment_changes compare examples/environment-changes/base.synthetic.json examples/environment-changes/head.synthetic.json
python -B -m coverwhy_environment_changes check examples/environment-changes/head.synthetic.json examples/environment-changes/requirements.synthetic.json --json
```

Expect recorded platform, Python version, encodings, locale, runtime flag, node declaration and reproduction-input drift; the head's project lock is missing. The second command reports two met numeric predicates (Python >=3.12 and <3.13.0, under the documented pre-release ordering), and two recorded mismatches (declared node <22, and OS family == linux). It is **not a gate**. No tool runs or installs and no raw digest values are shown in comparison output.

To capture actual local interpreter facts, use `python -B -m coverwhy_environment_changes snapshot`. The native Linux test exercises that command on the tested Python versions; native Windows/macOS capture has not yet been verified here.
