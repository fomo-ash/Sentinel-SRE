package incidents

import (
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"time"

	bolt "go.etcd.io/bbolt"
)

var ledgerBucket = []byte("remediation-v1")
var ledgerIDKey = []byte("id")

type durableLedger struct {
	db *bolt.DB
	id string
}

type ledgerAction struct {
	Request RemediationRequest `json:"request"`
	Receipt RemediationReceipt `json:"receipt"`
}

// OpenDurableStore restores the synthetic overlay and receipts before serving.
// The database is locked exclusively for the lifetime of this store.
func OpenDurableStore(path string) (*Store, error) {
	store, err := DefaultStore()
	if err != nil {
		return nil, err
	}
	db, err := bolt.Open(path, 0600, &bolt.Options{Timeout: time.Second})
	if err != nil {
		return nil, err
	}
	ledger := &durableLedger{db: db}
	err = db.Update(func(tx *bolt.Tx) error {
		bucket := tx.Bucket(ledgerBucket)
		if bucket == nil {
			key, _ := tx.Cursor().First()
			if key != nil {
				return errors.New("unsupported mock action ledger")
			}
			bucket, err = tx.CreateBucket(ledgerBucket)
			if err != nil {
				return err
			}
			var token [16]byte
			if _, err := rand.Read(token[:]); err != nil {
				return err
			}
			if err := bucket.Put(ledgerIDKey, []byte(hex.EncodeToString(token[:]))); err != nil {
				return err
			}
		}
		ledger.id = string(bucket.Get(ledgerIDKey))
		if _, err := hex.DecodeString(ledger.id); err != nil || len(ledger.id) != 32 {
			return errors.New("invalid mock action ledger ID")
		}
		return bucket.ForEach(func(key, value []byte) error {
			if string(key) == string(ledgerIDKey) {
				return nil
			}
			var entry ledgerAction
			if len(key) != 8 || json.Unmarshal(value, &entry) != nil || !store.validLedgerAction(entry) {
				return errors.New("invalid mock action ledger record")
			}
			store.rememberAction(entry.Request, entry.Receipt)
			return nil
		})
	})
	if err != nil {
		_ = db.Close()
		return nil, err
	}
	store.ledger = ledger
	return store, nil
}

func (s *Store) validLedgerAction(entry ledgerAction) bool {
	request, receipt := entry.Request, entry.Receipt
	_, repeatedAction := s.actions[request.ActionID]
	_, repeatedApproval := s.approvalUses[request.Approval.DecisionID]
	appliedAt, err := time.Parse(time.RFC3339Nano, receipt.AppliedAt)
	base, _ := time.Parse(time.RFC3339, s.health[request.IncidentID].ObservedAt)
	return !repeatedAction && !repeatedApproval && err == nil && appliedAt.After(base) &&
		ValidActionID(request.ActionID) && request.IncidentID == "diag-db-auth" && request.Service == "api" &&
		request.Action == RestoreSimulatedDBLogin && validApproval(request, appliedAt) == "" &&
		len(request.ProposalID) <= 128 && proposalIDPattern.MatchString(request.ProposalID) &&
		fingerprintPattern.MatchString(request.ProposalFingerprint) &&
		receipt.ActionID == request.ActionID && receipt.IncidentID == request.IncidentID &&
		receipt.Service == request.Service && receipt.Action == request.Action &&
		receipt.ProposalFingerprint == request.ProposalFingerprint && receipt.Status == "applied" &&
		receipt.ApprovalReference == request.Approval.DecisionID
}

func (l *durableLedger) commit(request RemediationRequest, receipt RemediationReceipt) error {
	encoded, err := json.Marshal(ledgerAction{Request: request, Receipt: receipt})
	if err != nil {
		return err
	}
	return l.db.Update(func(tx *bolt.Tx) error {
		bucket := tx.Bucket(ledgerBucket)
		sequence, err := bucket.NextSequence()
		if err != nil {
			return err
		}
		var key [8]byte
		binary.BigEndian.PutUint64(key[:], sequence)
		return bucket.Put(key[:], encoded)
	})
}

// LedgerIdentity distinguishes a durable ledger from a replacement or memory store.
func (s *Store) LedgerIdentity() (string, error) {
	if s == nil {
		return "", nil
	}
	s.mu.RLock()
	defer s.mu.RUnlock()
	if s.ledgerFailed {
		return "", LedgerUnavailable
	}
	if s.ledger == nil {
		return "", nil
	}
	return s.ledger.id, nil
}

// Close releases the database lock after the server stops using the store.
func (s *Store) Close() error {
	if s.ledger == nil {
		return nil
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.ledgerFailed = true
	return s.ledger.db.Close()
}
