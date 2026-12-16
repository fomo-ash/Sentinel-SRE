package main

import (
	"log"
	"log/slog"
	"net"
	"net/http"
	"os"
	"time"

	"github.com/sentinel-sre/mock-service/internal/api"
	"github.com/sentinel-sre/mock-service/internal/incidents"
)

// main validates embedded fixtures and optional action state before serving.
func main() {
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stderr, nil)))
	log.SetOutput(os.Stderr)
	token, err := workflowCredential(os.Getenv("SENTINEL_WORKFLOW_TOKEN_FILE"))
	if err != nil {
		log.Fatal(err)
	}
	var store *incidents.Store
	if path := os.Getenv("SENTINEL_MOCK_LEDGER_PATH"); path != "" {
		store, err = incidents.OpenDurableStore(path)
	} else {
		store, err = incidents.DefaultStore()
	}
	if err != nil {
		log.Fatalf("open synthetic incident store: %v", err)
	}
	port := os.Getenv("SENTINEL_MOCK_SERVICE_PORT")
	if port == "" {
		port = "8080"
	}
	server := &http.Server{
		Addr:              "127.0.0.1:" + port,
		Handler:           api.NewWorkflowHandler(store, token),
		ReadHeaderTimeout: 5 * time.Second,
	}
	listener, err := net.Listen("tcp", server.Addr)
	if err != nil {
		_ = store.Close()
		log.Fatalf("bind mock service: %v", err)
	}
	log.Printf("mock service listening on %s", listener.Addr())
	err = server.Serve(listener)
	_ = store.Close()
	log.Fatal(err)
}
