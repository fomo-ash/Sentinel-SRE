package main

import (
	"encoding/hex"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
)

func workflowCredential(path string) (string, error) {
	if path == "" {
		return "", nil
	}
	invalid := errors.New("workflow credential file must be private and contain one valid token")
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() {
		return "", invalid
	}
	if !privateCredentialPath(path) || !privateCredentialPath(filepath.Dir(path)) {
		return "", invalid
	}
	file, err := os.Open(path)
	if err != nil {
		return "", invalid
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, 67))
	token := strings.TrimSpace(string(data))
	decoded, decodeErr := hex.DecodeString(token)
	if err != nil || decodeErr != nil || len(decoded) != 32 || token != strings.ToLower(token) || len(data) > 66 {
		return "", invalid
	}
	return token, nil
}
