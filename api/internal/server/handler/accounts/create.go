package accounts

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"

	"github.com/gin-gonic/gin"
	"github.com/go-playground/validator/v10"
	"github.com/vlab-research/vlab/api/internal/helpers"
	"github.com/vlab-research/vlab/api/internal/server/middleware/auth"
	"github.com/vlab-research/vlab/api/internal/storage"
	"github.com/vlab-research/vlab/api/internal/types"
)

// PublicAccount is the only shape any accounts response may carry: no secret
// material and no internal identifiers cross the management API. The name is
// public; `details` never does.
type PublicAccount struct {
	Name     string            `json:"name"`
	AuthType types.AccountType `json:"authType"`
	// Only the list route sets this, to `{"createdAt": …}`; create carries
	// none of it, so the response can never echo back what was submitted.
	ConnectedAccount json.RawMessage `json:"connectedAccount,omitempty"`
}

func newPublicAccount(a types.Account) PublicAccount {
	return PublicAccount{
		Name:             a.Name,
		AuthType:         a.AuthType,
		ConnectedAccount: a.Account,
	}
}

var (
	// Uses a single instance and caches struct info
	validate *validator.Validate
)

type createResponse struct {
	Data PublicAccount `json:"data"`
}

// Gin handler used to create a new account object in the db
func CreateHandler(r storage.Repositories) gin.HandlerFunc {
	return func(ctx *gin.Context) {
		b, err := io.ReadAll(ctx.Request.Body)
		if err != nil {
			helpers.RespondError(ctx, http.StatusBadRequest, "invalid_request", "The request body could not be read")
			return
		}
		a, err := parsePayload(b)
		if err != nil {
			helpers.RespondError(ctx, http.StatusBadRequest, "invalid_request", err.Error())
			return
		}
		uid := auth.GetUserIdFrom(ctx)
		a.UserID = uid

		// Stale credentials are deleted so the same route serves updates
		err = r.Account.Delete(ctx, a)
		if err != nil && err != types.ErrAccountDoesNotExist {
			respondAccountError(ctx, err)
			return
		}
		err = r.Account.Create(ctx, a)
		if err != nil {
			respondAccountError(ctx, err)
			return
		}
		// The response carries only the account's public identity: the client
		// just sent every secret it holds, and the Facebook flow never sends one.
		ctx.JSON(http.StatusCreated, createResponse{Data: PublicAccount{
			Name:     a.Name,
			AuthType: a.AuthType,
		}})
	}
}

func respondAccountError(ctx *gin.Context, err error) {
	switch {
	case err == types.ErrAccountAlreadyExists:
		helpers.RespondError(ctx, http.StatusConflict, "already_exists", err.Error())
	case err == types.ErrAccountStillReferenced:
		helpers.RespondError(ctx, http.StatusConflict, "account_in_use", err.Error())
	case err == types.ErrAccountSaveFailed:
		helpers.RespondError(ctx, http.StatusInternalServerError, "internal_error", err.Error())
	default:
		helpers.RespondError(ctx, http.StatusInternalServerError, "internal_error", types.ErrAccountSaveFailed.Error())
	}
}

// parsePayload() is a simple parser to determine account type
func parsePayload(b []byte) (a types.Account, err error) {
	if err := json.Unmarshal(b, &a); err != nil {
		return a, fmt.Errorf("The request body is not a valid account")
	}

	switch a.AuthType {
	case types.FlyAccount:
		a.ConnectedAccount = &types.FlyConnectedAccount{}
	case types.TypeformAccount:
		a.ConnectedAccount = &types.TypeformConnectedAccount{}
	case types.AlchemerAccount:
		a.ConnectedAccount = &types.AlchemerConnectedAccount{}
	case types.FacebookAccount:
		a.ConnectedAccount = &types.FacebookConnectedAccount{}
	case types.QualtricsAccount:
		a.ConnectedAccount = &types.QualtricsConnectedAccount{}
	default:
		// API keys live in the adopt service; the other entities are minted
		// by it and never written through this route.
		return a, fmt.Errorf("'%s' is not an accepted account type", a.AuthType)
	}

	if err = json.Unmarshal(a.Account, a.ConnectedAccount); err != nil {
		return a, fmt.Errorf("The submitted credentials are not valid for this account type")
	}

	// Runs validation against required fields
	validate = validator.New()
	if err = validate.Struct(a); err != nil {
		return a, fmt.Errorf("The account is missing required fields")
	}

	return a, nil
}
