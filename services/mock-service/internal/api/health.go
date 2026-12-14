package api

import (
	"crypto/subtle"
	"encoding/json"
	"net/http"

	"github.com/sentinel-sre/mock-service/internal/incidents"
)

// NewHandler registers read-only diagnostics and disables the workflow routes.
func NewHandler(store *incidents.Store) http.Handler {
	return NewWorkflowHandler(store, "")
}

// NewWorkflowHandler registers local diagnostics and protected workflow routes.
func NewWorkflowHandler(store *incidents.Store, token string) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]string{"status": "ok"})
	})
	mux.Handle("GET /incidents/{id}/health", incidentHealthHandler(store))
	mux.Handle("GET /incidents/{id}/metrics", incidentMetricsHandler(store))
	mux.Handle("GET /incidents/{id}/logs", incidentLogsHandler(store))
	mux.Handle("POST /incidents/{id}/remediations", requireWorkflow(token, remediationHandler(store)))
	mux.Handle("GET /incidents/{id}/remediations/{action_id}", requireWorkflow(token, remediationReceiptHandler(store)))
	return mux
}

func requireWorkflow(token string, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if token == "" || subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), []byte("Bearer "+token)) != 1 {
			w.Header().Set("Content-Type", "application/json")
			w.Header().Set("WWW-Authenticate", "Bearer")
			writeRemediationError(w, http.StatusUnauthorized, "workflow_authorization_required")
			return
		}
		next.ServeHTTP(w, r)
	})
}
