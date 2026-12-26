import hashlib
import json
from pathlib import Path

ROOT = Path("validation/v080_real_world/fixtures")


def write_json(rel: str, obj: object) -> None:
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8", newline="\n")


def write_text(rel: str, text: str) -> None:
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    # ------------------------------------------------------------------
    # Case 01: AWS SDK v3 esbuild bundle regression (aws/aws-sdk-js-v3#7607)
    # ------------------------------------------------------------------
    write_json(
        "01_aws_sdk_bundle/base.meta.json",
        {
            "inputs": {
                "src/index.js": {"bytes": 16620, "imports": []},
                "node_modules/@aws-sdk/client-ec2/dist-es/EC2Client.js": {
                    "bytes": 31200,
                    "imports": [],
                },
                "node_modules/@aws-sdk/client-ec2/dist-es/EC2.js": {
                    "bytes": 1158676,
                    "imports": [],
                },
            },
            "outputs": {
                "dist/barebones.js": {
                    "bytes": 47820,
                    "entryPoint": "src/index.js",
                    "imports": [],
                    "exports": [],
                    "inputs": {
                        "src/index.js": {"bytesInOutput": 16620},
                        "node_modules/@aws-sdk/client-ec2/dist-es/EC2Client.js": {
                            "bytesInOutput": 31200
                        },
                    },
                },
                "dist/aggregate.js": {
                    "bytes": 1158676,
                    "imports": [],
                    "exports": [],
                    "inputs": {
                        "node_modules/@aws-sdk/client-ec2/dist-es/EC2.js": {
                            "bytesInOutput": 1158676
                        },
                    },
                },
            },
        },
    )
    write_json(
        "01_aws_sdk_bundle/head.meta.json",
        {
            "inputs": {
                "src/index.js": {"bytes": 16620, "imports": []},
                "node_modules/@aws-sdk/client-ec2/dist-es/EC2Client.js": {
                    "bytes": 31200,
                    "imports": [],
                },
                "node_modules/@aws-sdk/client-ec2/dist-es/schemas/schemas_0.js": {
                    "bytes": 82402,
                    "imports": [],
                },
                "node_modules/@aws-sdk/client-ec2/dist-es/EC2.js": {
                    "bytes": 848896,
                    "imports": [],
                },
            },
            "outputs": {
                "dist/barebones.js": {
                    "bytes": 130222,
                    "entryPoint": "src/index.js",
                    "imports": [],
                    "exports": [],
                    "inputs": {
                        "src/index.js": {"bytesInOutput": 16620},
                        "node_modules/@aws-sdk/client-ec2/dist-es/EC2Client.js": {
                            "bytesInOutput": 31200
                        },
                        "node_modules/@aws-sdk/client-ec2/dist-es/schemas/schemas_0.js": {
                            "bytesInOutput": 82402
                        },
                    },
                },
                "dist/aggregate.js": {
                    "bytes": 848896,
                    "imports": [],
                    "exports": [],
                    "inputs": {
                        "node_modules/@aws-sdk/client-ec2/dist-es/EC2.js": {
                            "bytesInOutput": 848896
                        },
                    },
                },
            },
        },
    )

    # ------------------------------------------------------------------
    # Case 02: Ruff dirty baseline (daniel-ospina/tortoise#5203)
    # ------------------------------------------------------------------
    write_json(
        "02_ruff_dirty_baseline/base.sarif.json",
        {
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {"driver": {"name": "ruff", "version": "0.16.4"}},
                    "results": [
                        {
                            "ruleId": "SIM401",
                            "level": "error",
                            "message": {"text": "Use dict.get instead of an if block"},
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {
                                            "uri": "tests/test_onboarding_endpoints.py"
                                        },
                                        "region": {"startLine": 1320, "startColumn": 16},
                                    }
                                }
                            ],
                        },
                        {
                            "ruleId": "I001",
                            "level": "error",
                            "message": {"text": "Import block is un-sorted"},
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {"uri": "src/service.py"},
                                        "region": {"startLine": 1, "startColumn": 1},
                                    }
                                }
                            ],
                        },
                    ],
                }
            ],
        },
    )
    write_json(
        "02_ruff_dirty_baseline/head_new_error_and_shift.sarif.json",
        {
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {"driver": {"name": "ruff", "version": "0.16.4"}},
                    "results": [
                        {
                            "ruleId": "SIM401",
                            "level": "error",
                            "message": {"text": "Use dict.get instead of an if block"},
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {
                                            "uri": "tests/test_onboarding_endpoints.py"
                                        },
                                        "region": {"startLine": 1325, "startColumn": 16},
                                    }
                                }
                            ],
                        },
                        {
                            "ruleId": "I001",
                            "level": "error",
                            "message": {"text": "Import block is un-sorted"},
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {"uri": "src/service.py"},
                                        "region": {"startLine": 1, "startColumn": 1},
                                    }
                                }
                            ],
                        },
                        {
                            "ruleId": "F841",
                            "level": "error",
                            "message": {
                                "text": "Local variable unused_token is assigned to but never used"
                            },
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {"uri": "src/auth.py"},
                                        "region": {"startLine": 42, "startColumn": 5},
                                    }
                                }
                            ],
                        },
                    ],
                }
            ],
        },
    )
    write_json(
        "02_ruff_dirty_baseline/head_clean_pr.sarif.json",
        {
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {"driver": {"name": "ruff", "version": "0.16.4"}},
                    "results": [
                        {
                            "ruleId": "SIM401",
                            "level": "error",
                            "message": {"text": "Use dict.get instead of an if block"},
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {
                                            "uri": "tests/test_onboarding_endpoints.py"
                                        },
                                        "region": {"startLine": 1320, "startColumn": 16},
                                    }
                                }
                            ],
                        },
                        {
                            "ruleId": "I001",
                            "level": "error",
                            "message": {"text": "Import block is un-sorted"},
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {"uri": "src/service.py"},
                                        "region": {"startLine": 1, "startColumn": 1},
                                    }
                                }
                            ],
                        },
                    ],
                }
            ],
        },
    )

    # ------------------------------------------------------------------
    # Case 03: Terraform provider upgrade forced replacement (aws#46402)
    # ------------------------------------------------------------------
    write_json(
        "03_terraform_provider_replace/base.plan.json",
        {
            "format_version": "1.2",
            "terraform_version": "1.12.2",
            "complete": True,
            "errored": False,
            "applyable": True,
            "resource_changes": [
                {
                    "address": 'aws_bcmdataexports_export.export["carbon"]',
                    "name": "export",
                    "type": "aws_bcmdataexports_export",
                    "mode": "managed",
                    "provider_name": "registry.terraform.io/hashicorp/aws",
                    "change": {
                        "actions": ["no-op"],
                        "before": {
                            "id": "arn:aws:bcm-data-exports:us-east-1:1234567890:export/carbon-abc",
                            "api_token": "SYNTHETIC_SECRET_TOKEN_DO_NOT_LEAK_9911",
                        },
                        "after": {
                            "id": "arn:aws:bcm-data-exports:us-east-1:1234567890:export/carbon-abc",
                            "api_token": "SYNTHETIC_SECRET_TOKEN_DO_NOT_LEAK_9911",
                        },
                        "before_sensitive": {"api_token": True},
                        "after_sensitive": {"api_token": True},
                    },
                }
            ],
        },
    )
    write_json(
        "03_terraform_provider_replace/head.plan.json",
        {
            "format_version": "1.2",
            "terraform_version": "1.12.2",
            "complete": True,
            "errored": False,
            "applyable": True,
            "resource_changes": [
                {
                    "address": 'aws_bcmdataexports_export.export["carbon"]',
                    "name": "export",
                    "type": "aws_bcmdataexports_export",
                    "mode": "managed",
                    "provider_name": "registry.terraform.io/hashicorp/aws",
                    "action_reason": "replace_because_cannot_update",
                    "change": {
                        "actions": ["delete", "create"],
                        "replace_paths": [["data_query", 0, "table_configurations"]],
                        "before": {
                            "id": "arn:aws:bcm-data-exports:us-east-1:1234567890:export/carbon-abc",
                            "api_token": "SYNTHETIC_SECRET_TOKEN_DO_NOT_LEAK_9911",
                        },
                        "after": {
                            "api_token": "SYNTHETIC_SECRET_TOKEN_DO_NOT_LEAK_9911",
                        },
                        "after_unknown": {"id": True},
                        "before_sensitive": {"api_token": True},
                        "after_sensitive": {"api_token": True},
                    },
                }
            ],
        },
    )

    # ------------------------------------------------------------------
    # Case 04: Terraform AzureRM case-only ID replacement hazard (azurerm#32031)
    # ------------------------------------------------------------------
    write_json(
        "04_terraform_case_only_hazard/plan.json",
        {
            "format_version": "1.2",
            "terraform_version": "1.14.3",
            "complete": True,
            "errored": False,
            "applyable": True,
            "resource_changes": [
                {
                    "address": "azurerm_container_app_environment_certificate.cert",
                    "name": "cert",
                    "type": "azurerm_container_app_environment_certificate",
                    "mode": "managed",
                    "provider_name": "registry.terraform.io/hashicorp/azurerm",
                    "action_reason": "replace_because_cannot_update",
                    "change": {
                        "actions": ["delete", "create"],
                        "replace_paths": [["identity_id"]],
                        "before": {
                            "identity_id": "/subscriptions/0000/resourcegroups/prod-rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/app-id"
                        },
                        "after": {
                            "identity_id": "/subscriptions/0000/resourceGroups/prod-rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/app-id"
                        },
                    },
                }
            ],
        },
    )

    # ------------------------------------------------------------------
    # Case 05: Benchmark environment drift (elevator-core#889 & julia#57573)
    # ------------------------------------------------------------------
    write_text(
        "05_benchmark_env_drift/benchstat.csv",
        (
            "goos: linux\n"
            "goarch: amd64\n"
            "pkg: example.test/elevator\n"
            "cpu: AMD EPYC 7763\n"
            ",before.txt,,after.txt,,,\n"
            ",sec/op,CI,sec/op,CI,vs base,P\n"
            "Dispatch10e50s-4,3.4269e-05,1%,3.9771e-05,2%,+16.06%,p=0.000 n=10\n"
            "MultiGroupStep-4,1.2000e-05,1%,1.3488e-05,1%,+12.40%,p=0.000 n=10\n"
            "geomean,2.0279e-05,,2.3161e-05,,+14.21%,\n"
        ),
    )
    write_json(
        "05_benchmark_env_drift/env_drift.json",
        {
            "before": {
                "benchmark": "dispatch/10e_50s",
                "cpu": "AMD EPYC 7763",
                "toolchain": "rustc 1.88.0-nightly (2026-05-20)",
                "config": "release",
            },
            "after": {
                "benchmark": "dispatch/10e_50s",
                "cpu": "AMD EPYC 7763",
                "toolchain": "rustc 1.88.0-nightly (2026-05-29)",
                "config": "release",
            },
        },
    )
    write_json(
        "05_benchmark_env_drift/env_same.json",
        {
            "before": {
                "benchmark": "dispatch/10e_50s",
                "cpu": "AMD EPYC 7763",
                "toolchain": "rustc 1.88.0-nightly (2026-05-20)",
                "config": "release",
            },
            "after": {
                "benchmark": "dispatch/10e_50s",
                "cpu": "AMD EPYC 7763",
                "toolchain": "rustc 1.88.0-nightly (2026-05-20)",
                "config": "release",
            },
        },
    )

    # ------------------------------------------------------------------
    # Case 06: Dependency-lock drift & cosmetic reorder noise (hermes-agent#135795)
    # ------------------------------------------------------------------
    write_text(
        "06_uv_lock_reorder_drift/base.uv.lock",
        (
            "version = 1\n"
            "revision = 5\n"
            'requires-python = ">=3.11"\n'
            "\n"
            "[options.exclude-newer-package]\n"
            'zeta = "2026-09-01T00:00:00Z"\n'
            'alpha = "2026-09-01T00:00:00Z"\n'
            "\n"
            "[[package]]\n"
            'name = "aiohttp"\n'
            'version = "3.14.3"\n'
            'source = { registry = "https://pypi.org/simple" }\n'
            'dependencies = [\n    { name = "multidict" },\n]\n'
            "\n"
            "[[package]]\n"
            'name = "multidict"\n'
            'version = "6.7.1"\n'
            'source = { registry = "https://pypi.org/simple" }\n'
        ),
    )
    write_text(
        "06_uv_lock_reorder_drift/head.uv.lock",
        (
            "version = 1\n"
            "revision = 5\n"
            'requires-python = ">=3.11"\n'
            "\n"
            "[options.exclude-newer-package]\n"
            'alpha = "2026-09-01T00:00:00Z"\n'
            'zeta = "2026-09-01T00:00:00Z"\n'
            "\n"
            "[[package]]\n"
            'name = "aiohttp"\n'
            'version = "3.14.3"\n'
            'source = { registry = "https://pypi.org/simple" }\n'
            'dependencies = [\n    { name = "multidict" },\n]\n'
            "\n"
            "[[package]]\n"
            'name = "multidict"\n'
            'version = "6.9.1"\n'
            'source = { registry = "https://pypi.org/simple" }\n'
        ),
    )

    # ------------------------------------------------------------------
    # Case 07: Migration checksum CRLF drift + Squawk SQL hazard (codex#23863 & EziAgric#468)
    # ------------------------------------------------------------------
    sql_lf = b"CREATE TABLE logs (id INTEGER PRIMARY KEY, body TEXT NOT NULL);\n"
    sql_crlf = b"CREATE TABLE logs (id INTEGER PRIMARY KEY, body TEXT NOT NULL);\r\n"
    sql_drop = b"ALTER TABLE logs DROP COLUMN body;\n"
    sha_lf = hashlib.sha256(sql_lf).hexdigest()
    sha_crlf = hashlib.sha256(sql_crlf).hexdigest()
    sha_drop = hashlib.sha256(sql_drop).hexdigest()

    write_json(
        "07_migration_checksum_crlf/base.json",
        {
            "schema_version": 1,
            "complete": True,
            "order": {"kind": "integer", "contiguous": True, "first": 1, "append_only": True},
            "migrations": [
                {
                    "id": "0001_logs",
                    "path": "migrations/0001_logs.sql",
                    "sha256": sha_lf,
                    "sequence": 1,
                    "applied": True,
                    "applied_sha256": sha_lf,
                }
            ],
        },
    )
    write_json(
        "07_migration_checksum_crlf/head.json",
        {
            "schema_version": 1,
            "complete": True,
            "order": {"kind": "integer", "contiguous": True, "first": 1, "append_only": True},
            "migrations": [
                {
                    "id": "0001_logs",
                    "path": "migrations/0001_logs.sql",
                    "sha256": sha_crlf,
                    "sequence": 1,
                    "applied": True,
                    "applied_sha256": sha_lf,
                },
                {
                    "id": "0002_drop_col",
                    "path": "migrations/0002_drop_col.sql",
                    "sha256": sha_drop,
                    "sequence": 2,
                },
            ],
        },
    )
    write_json(
        "07_migration_checksum_crlf/squawk.json",
        [
            {
                "file": "migrations/0002_drop_col.sql",
                "line": 0,
                "column": 0,
                "line_end": 0,
                "column_end": 34,
                "level": "Warning",
                "message": "Dropping a column may break existing clients.",
                "note": None,
                "help": "Remove column usage before dropping.",
                "rule_name": "ban-drop-column",
            }
        ],
    )

    # ------------------------------------------------------------------
    # Case 08: OpenAPI 3.1 $ref sibling x-sunset removal (oasdiff#1361)
    # ------------------------------------------------------------------
    write_json(
        "08_openapi_ref_sunset/base.openapi.json",
        {
            "openapi": "3.1.0",
            "info": {"title": "Orders API", "version": "1.0.0"},
            "paths": {
                "/orders": {
                    "post": {
                        "requestBody": {
                            "required": True,
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "legacyCode": {
                                                "$ref": "#/components/schemas/Code",
                                                "deprecated": True,
                                                "x-sunset": "2027-06-01",
                                            },
                                            "activeCode": {
                                                "$ref": "#/components/schemas/Code",
                                            },
                                        },
                                    }
                                }
                            },
                        },
                        "responses": {"200": {"description": "OK"}},
                    }
                }
            },
            "components": {"schemas": {"Code": {"type": "string"}}},
        },
    )
    write_json(
        "08_openapi_ref_sunset/head.openapi.json",
        {
            "openapi": "3.1.0",
            "info": {"title": "Orders API", "version": "1.1.0"},
            "paths": {
                "/orders": {
                    "post": {
                        "requestBody": {
                            "required": True,
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "activeCode": {
                                                "$ref": "#/components/schemas/Code",
                                            },
                                        },
                                    }
                                }
                            },
                        },
                        "responses": {"200": {"description": "OK"}},
                    }
                }
            },
            "components": {"schemas": {"Code": {"type": "string"}}},
        },
    )

    # ------------------------------------------------------------------
    # Case 09: SBOM copyleft introduction + vanished npm ecosystem (labelyard#154)
    # ------------------------------------------------------------------
    write_json(
        "09_sbom_copyleft_scope_drop/base.cdx.json",
        {
            "bomFormat": "CycloneDX",
            "specVersion": "1.6",
            "version": 1,
            "metadata": {
                "component": {
                    "type": "application",
                    "bom-ref": "labelyard",
                    "name": "labelyard",
                    "version": "1.0.0",
                    "purl": "pkg:pypi/labelyard@1.0.0",
                }
            },
            "components": [
                {
                    "type": "library",
                    "bom-ref": "fastapi",
                    "name": "fastapi",
                    "version": "0.115.0",
                    "purl": "pkg:pypi/fastapi@0.115.0",
                    "licenses": [{"license": {"id": "MIT"}}],
                },
                {
                    "type": "library",
                    "bom-ref": "react",
                    "name": "react",
                    "version": "19.3.1",
                    "purl": "pkg:npm/react@19.3.1",
                    "licenses": [{"license": {"id": "MIT"}}],
                },
            ],
        },
    )
    write_json(
        "09_sbom_copyleft_scope_drop/head.cdx.json",
        {
            "bomFormat": "CycloneDX",
            "specVersion": "1.6",
            "version": 1,
            "metadata": {
                "component": {
                    "type": "application",
                    "bom-ref": "labelyard",
                    "name": "labelyard",
                    "version": "1.1.0",
                    "purl": "pkg:pypi/labelyard@1.1.0",
                }
            },
            "components": [
                {
                    "type": "library",
                    "bom-ref": "fastapi",
                    "name": "fastapi",
                    "version": "0.115.0",
                    "purl": "pkg:pypi/fastapi@0.115.0",
                    "licenses": [{"license": {"id": "MIT"}}],
                },
                {
                    "type": "library",
                    "bom-ref": "brother-ql",
                    "name": "brother_ql",
                    "version": "0.9.4",
                    "purl": "pkg:pypi/brother-ql@0.9.4",
                    "licenses": [{"license": {"id": "GPL-3.0-or-later"}}],
                },
            ],
        },
    )
    write_json(
        "09_sbom_copyleft_scope_drop/policy.json",
        {"allow": ["MIT", "Apache-2.0"], "deny": ["GPL-3.0-or-later", "LGPL-2.1-or-later"]},
    )

    # ------------------------------------------------------------------
    # Case 10: Config .env.example drift (OpenTranscribe#539) & K8s immutable selector (AKS#5582)
    # ------------------------------------------------------------------
    write_text(
        "10_config_env_and_k8s_drift/base.env.example",
        (
            "ENGINE_DIARIZER_BACKEND=pyannote\n"
            "GPU_DEFAULT_CONCURRENCY=4\n"
            "KEYCLOAK_ISSUER_URL=https://auth.example.com\n"
            "DB_PASSWORD=SYNTHETIC_ENV_SECRET_4422\n"
        ),
    )
    write_text(
        "10_config_env_and_k8s_drift/head.env.example",
        (
            "ENGINE_DIARIZER_BACKEND=native\n"
            "OIDC_ISSUER_URL=https://auth.example.com\n"
            "DB_PASSWORD=SYNTHETIC_ENV_SECRET_4422\n"
        ),
    )
    write_json(
        "10_config_env_and_k8s_drift/base.k8s.json",
        {
            "apiVersion": "v1",
            "kind": "List",
            "items": [
                {
                    "apiVersion": "apps/v1",
                    "kind": "Deployment",
                    "metadata": {"name": "argocd-server", "namespace": "argocd"},
                    "spec": {
                        "selector": {"matchLabels": {"app.kubernetes.io/name": "argocd-server"}},
                        "template": {
                            "spec": {
                                "containers": [
                                    {
                                        "name": "argocd-server",
                                        "image": "quay.io/argoproj/argocd:v2.13.0",
                                    }
                                ]
                            }
                        },
                    },
                }
            ],
        },
    )
    write_json(
        "10_config_env_and_k8s_drift/head.k8s.json",
        {
            "apiVersion": "v1",
            "kind": "List",
            "items": [
                {
                    "apiVersion": "apps/v1",
                    "kind": "Deployment",
                    "metadata": {"name": "argocd-server", "namespace": "argocd"},
                    "spec": {
                        "selector": {
                            "matchLabels": {
                                "app.kubernetes.io/name": "argocd-server",
                                "app.kubernetes.io/part-of": "aks-extension",
                            }
                        },
                        "template": {
                            "spec": {
                                "containers": [
                                    {
                                        "name": "argocd-server",
                                        "image": "quay.io/argoproj/argocd:v2.13.1",
                                    }
                                ]
                            }
                        },
                    },
                }
            ],
        },
    )

    # ------------------------------------------------------------------
    # Stress-test fixtures
    # ------------------------------------------------------------------
    write_json(
        "stress/incomplete_migrations_base.json",
        {
            "schema_version": 1,
            "complete": False,
            "order": {"kind": "none"},
            "migrations": [
                {"id": "0001_logs", "path": "migrations/0001_logs.sql", "sha256": sha_lf}
            ],
        },
    )
    write_json(
        "stress/incomplete_migrations_head.json",
        {
            "schema_version": 1,
            "complete": False,
            "order": {"kind": "none"},
            "migrations": [],
        },
    )
    write_json(
        "stress/incomplete_tfplan.json",
        {
            "format_version": "1.2",
            "terraform_version": "1.12.2",
            "complete": False,
            "errored": True,
            "applyable": False,
            "resource_changes": [],
        },
    )
    write_text("stress/truncated.json", '{"version": "2.1.0", "runs": [')
    write_text("stress/duplicate_keys.json", '{"format_version": "1.2", "format_version": "1.2", "resource_changes": []}\n')
    write_text("stress/yaml_not_json.yaml", "openapi: 3.1.0\ninfo:\n  title: Test\n")

    print("All 10 case fixtures and stress fixtures generated cleanly.")


if __name__ == "__main__":
    main()
