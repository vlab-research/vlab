package storage

import (
	"context"
	"errors"
	"testing"

	"github.com/DATA-DOG/go-sqlmock"
	"github.com/stretchr/testify/require"

	"github.com/vlab-research/vlab/api/internal/types"
	sourcetypes "github.com/vlab-research/vlab/inference/sources/types"
)

func Test_AccountRepository_Create_Account(t *testing.T) {
	assert := require.New(t)

	t.Run("with valid fly credentials", func(t *testing.T) {
		a := types.Account{
			UserID:   "auth0|61916c1dab79c900713936de",
			Name:     "fly123",
			AuthType: "fly",
			ConnectedAccount: types.FlyConnectedAccount{
				CreatedAt: 0,
				Credentials: sourcetypes.FlyCredentials{
					APIKey: "supersecret",
				},
			},
		}
		expectedCredentials := "{\"api_key\":\"supersecret\"}"

		db, sqlMock, err := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherEqual))
		assert.NoError(err)
		q := "INSERT INTO credentials (user_id, entity, key, details) VALUES ($1, $2, $3, $4)"
		sqlMock.ExpectExec(q).
			WithArgs(a.UserID, a.AuthType, a.Name, expectedCredentials).
			WillReturnResult(sqlmock.NewResult(1, 1))

		repo := NewAccountRepository(db)

		err = repo.Create(context.Background(), a)

		assert.NoError(err)
		assert.NoError(sqlMock.ExpectationsWereMet())
	})

	t.Run("mapping a unique violation onto the duplicate sentinel", func(t *testing.T) {
		a := types.Account{
			UserID:   "auth0|61916c1dab79c900713936de",
			Name:     "fly123",
			AuthType: "fly",
			ConnectedAccount: types.FlyConnectedAccount{
				Credentials: sourcetypes.FlyCredentials{
					APIKey: "supersecret",
				},
			},
		}

		db, sqlMock, _ := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherEqual))
		q := "INSERT INTO credentials (user_id, entity, key, details) VALUES ($1, $2, $3, $4)"
		sqlMock.ExpectExec(q).
			WithArgs(a.UserID, a.AuthType, a.Name, `{"api_key":"supersecret"}`).
			WillReturnError(errors.New(`pq: duplicate key value violates unique constraint "credentials_pkey" (SQLSTATE 23505)`))

		repo := NewAccountRepository(db)

		err := repo.Create(context.Background(), a)

		assert.ErrorIs(err, types.ErrAccountAlreadyExists)
		assert.NotContains(err.Error(), "fly123")
	})

	t.Run("mapping any other driver failure onto the generic sentinel", func(t *testing.T) {
		a := types.Account{
			UserID:   "auth0|61916c1dab79c900713936de",
			Name:     "fly123",
			AuthType: "fly",
			ConnectedAccount: types.FlyConnectedAccount{
				Credentials: sourcetypes.FlyCredentials{
					APIKey: "supersecret",
				},
			},
		}

		db, sqlMock, _ := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherEqual))
		q := "INSERT INTO credentials (user_id, entity, key, details) VALUES ($1, $2, $3, $4)"
		sqlMock.ExpectExec(q).
			WithArgs(a.UserID, a.AuthType, a.Name, `{"api_key":"supersecret"}`).
			WillReturnError(errors.New("pq: connection refused"))

		repo := NewAccountRepository(db)

		err := repo.Create(context.Background(), a)

		assert.ErrorIs(err, types.ErrAccountSaveFailed)
	})
}

func Test_AccountRepository_Delete_Account(t *testing.T) {
	assert := require.New(t)

	t.Run("deletes valid account", func(t *testing.T) {
		a := types.Account{
			UserID:   "auth0|61916c1dab79c900713936de",
			Name:     "fly123",
			AuthType: "fly",
		}

		db, sqlMock, err := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherEqual))
		assert.NoError(err)
		q := `
		DELETE FROM credentials 
		WHERE user_id = $1
		AND entity = $2 
		AND key = $3
		`
		sqlMock.ExpectExec(q).
			WithArgs(a.UserID, a.AuthType, a.Name).
			WillReturnResult(sqlmock.NewResult(1, 1))

		repo := NewAccountRepository(db)

		err = repo.Delete(context.Background(), a)

		assert.NoError(err)
		assert.NoError(sqlMock.ExpectationsWereMet())
	})

	t.Run("mapping an FK violation onto the still-referenced sentinel", func(t *testing.T) {
		a := types.Account{
			UserID:   "auth0|61916c1dab79c900713936de",
			Name:     "fly123",
			AuthType: "fly",
		}

		db, sqlMock, _ := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherEqual))
		q := `
		DELETE FROM credentials 
		WHERE user_id = $1
		AND entity = $2 
		AND key = $3
		`
		sqlMock.ExpectExec(q).
			WithArgs(a.UserID, a.AuthType, a.Name).
			WillReturnError(errors.New(`pq: delete on table "credentials" violates foreign key constraint "credentials_key_exists" on table "studies" (SQLSTATE 23503)`))

		repo := NewAccountRepository(db)

		err := repo.Delete(context.Background(), a)

		assert.ErrorIs(err, types.ErrAccountStillReferenced)
	})

	t.Run("mapping any other driver failure onto the generic sentinel", func(t *testing.T) {
		a := types.Account{
			UserID:   "auth0|61916c1dab79c900713936de",
			Name:     "fly123",
			AuthType: "fly",
		}

		db, sqlMock, _ := sqlmock.New(sqlmock.QueryMatcherOption(sqlmock.QueryMatcherEqual))
		q := `
		DELETE FROM credentials 
		WHERE user_id = $1
		AND entity = $2 
		AND key = $3
		`
		sqlMock.ExpectExec(q).
			WithArgs(a.UserID, a.AuthType, a.Name).
			WillReturnError(errors.New("pq: connection refused"))

		repo := NewAccountRepository(db)

		err := repo.Delete(context.Background(), a)

		assert.ErrorIs(err, types.ErrAccountSaveFailed)
	})
}
