# Go process entry point

This folder creates the executable bundled into native Python wheels. It serves fixed synthetic observations and, only when the workflow has recorded approval, one simulated database-login restoration. It never binds to a non-loopback interface or uses real infrastructure credentials.

| File | Main function | Responsibility |
| --- | --- | --- |
| `main.go` | `main` | Installs structured logging, loads the optional private workflow credential, opens either embedded fixtures or the configured bbolt ledger, builds the HTTP handler, and listens on `127.0.0.1` only. `SENTINEL_MOCK_SERVICE_PORT` defaults to 8080; port `0` lets the OS allocate one. Startup fails if fixtures, credential, ledger, or bind are invalid. The store is closed when serving stops. |
| `credential.go` | `workflowCredential` | Reads the credential file only when configured and checks its content and permissions before an action route can use it. The credential is runtime data, not embedded in fixtures or graph state. |
| `credential_windows.go` | `privateCredentialPath`, `accountOnlyACL` | Windows-specific owner and access-control validation for the credential file. Rejects a path whose ACL permits unintended access. |
| `credential_unix.go` | `privateCredentialPath` | Unix-specific owner/mode checks for the same private-file contract. Build tags select the operating-system implementation. |

`main` delegates route validation to [`internal/api`](../../internal/api/README.md) and fixture/ledger semantics to [`internal/incidents`](../../internal/incidents/README.md). The [mock-service operator guide](../../README.md) has environment variables and example requests. The installed `sentinel demo` owns a temporary process and state directory so exercises do not touch an existing mock ledger.
