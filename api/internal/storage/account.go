package storage

import (
	"context"
	"database/sql"
	"fmt"
	"github.com/vlab-research/vlab/api/internal/types"
	"strings"
	"time"
)

type AccountRepository struct {
	db *sql.DB
}

func NewAccountRepository(db *sql.DB) *AccountRepository {
	return &AccountRepository{
		db: db,
	}
}

// Creates a new account object in the database

// Accounts map to the credentials table in the database in the following way:

// authType -> entity (this is used as the "Source")
// ConnectedAccount.Credentials -> details
// Name -> key
// UserId -> user_id

// user_id, name i.e key need to be unique
func (r *AccountRepository) Create(
	ctx context.Context,
	a types.Account,
) error {

	c, err := a.ConnectedAccount.MarshalCredentials()
	if err != nil {
		return handleCreateError(err)
	}

	q := "INSERT INTO credentials (user_id, entity, key, details) VALUES ($1, $2, $3, $4)"
	_, err = r.db.ExecContext(
		ctx,
		q,
		a.UserID,
		a.AuthType,
		a.Name,
		c,
	)

	if err != nil {
		return handleCreateError(err)
	}

	return nil
}

// Deletes a credential based on three fields user_id, entity and key (unique)
func (r *AccountRepository) Delete(
	ctx context.Context,
	a types.Account,
) error {

	q := `
		DELETE FROM credentials 
		WHERE user_id = $1
		AND entity = $2 
		AND key = $3
		`
	result, err := r.db.ExecContext(
		ctx,
		q,
		a.UserID,
		a.AuthType,
		a.Name,
	)

	if err != nil {
		if isForeignKeyViolation(err) {
			return types.ErrAccountStillReferenced
		}
		return types.ErrAccountSaveFailed
	}

	rowsAffected, err := result.RowsAffected()

	if rowsAffected == 0 {
		return types.ErrAccountDoesNotExist
	}

	return err
}

func isUniqueViolation(e error) bool {
	return strings.Contains(e.Error(), "SQLSTATE 23505")
}

func isForeignKeyViolation(e error) bool {
	return strings.Contains(e.Error(), "SQLSTATE 23503")
}

// Both the marshalling failure and the driver error are mapped onto one of
// two sentinels: the caller learns that the name is taken, or that the write
// failed — never which value collided or what the database said.
func handleCreateError(e error) error {
	if isUniqueViolation(e) {
		return types.ErrAccountAlreadyExists
	}
	return types.ErrAccountSaveFailed
}

// List returns only what the management UI is allowed to see: the account's
// public identity and when it was created. `details` is never selected, and
// API-key rows (the adopt service's domain) are invisible to this route.
func (r *AccountRepository) List(
	ctx context.Context,
	offset, limit int,
	userId, accType string,
) ([]types.Account, error) {
	accounts := []types.Account{}

	q := `
		SELECT user_id, entity, key, created
		FROM credentials 
		WHERE user_id = $3 
		AND entity NOT IN ('api_token', 'api_token_revoked', 'api_key')
		`
	args := []any{offset, limit, userId}
	if accType != "not set" {
		args = append(args, accType)
		q = fmt.Sprintf("%s%s\n", q, "AND entity = $4")
	}
	q = fmt.Sprintf("%s%s", q, `ORDER BY created DESC OFFSET $1 LIMIT $2`)
	rows, err := r.db.Query(q, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	for rows.Next() {
		var userID, entity, key string
		var created time.Time
		if err := rows.Scan(&userID, &entity, &key, &created); err != nil {
			return nil, err
		}
		var authType = types.AccountType(entity)

		accounts = append(accounts, types.Account{
			Name:     key,
			UserID:   userID,
			AuthType: authType,
			Account: []byte(fmt.Sprintf(
				`{"createdAt": "%s"}`,
				created,
			)),
		})
	}

	return accounts, nil
}
