package facebook

import (
	"net/http"

	"github.com/gin-gonic/gin"
	fb "github.com/huandu/facebook/v2"
	"github.com/vlab-research/vlab/api/internal/helpers"
	"github.com/vlab-research/vlab/api/internal/server/middleware/auth"
	"github.com/vlab-research/vlab/api/internal/storage"
	"github.com/vlab-research/vlab/api/internal/types"
)

type request struct {
	Code string `json:"code" binding:"required"`
}

type createResponse struct {
	Data publicAccount `json:"data"`
}

// Mirrors accounts.PublicAccount: the OAuth exchange result must not be echoed
// back, so the response carries only the account's public identity.
type publicAccount struct {
	Name     string            `json:"name"`
	AuthType types.AccountType `json:"authType"`
}

// Takes a code generated from the Facebook Auth0 flow and generates a set of credentials
func GenerateToken(a *fb.App, r storage.Repositories) gin.HandlerFunc {
	return func(ctx *gin.Context) {
		req := &request{}
		if err := ctx.ShouldBindJSON(req); err != nil {
			helpers.RespondError(ctx, http.StatusBadRequest, "invalid_request", "A Facebook authorization code is required")
			return
		}
		token, expire, _, err := a.ParseCodeInfo(req.Code, "")
		if err != nil {
			// The SDK error can name app ids and response payloads; it stays server-side.
			helpers.RespondError(ctx, http.StatusBadRequest, "invalid_request", "The Facebook authorization code could not be exchanged")
			return
		}
		account := types.Account{
			UserID:   auth.GetUserIdFrom(ctx),
			AuthType: "facebook",
			Name:     "Facebook",
			ConnectedAccount: &types.FacebookConnectedAccount{
				Credentials: types.FacebookCredentials{
					AccessToken: token,
					ExpiresIn:   expire,
					TokenType:   "bearer",
				},
			},
		}
		// Stale Facebook credentials are deleted to avoid duplication
		err = r.Account.Delete(ctx, account)
		if err != nil && err != types.ErrAccountDoesNotExist {
			respondAccountError(ctx, err)
			return
		}
		err = r.Account.Create(ctx, account)
		if err != nil {
			respondAccountError(ctx, err)
			return
		}

		ctx.JSON(http.StatusCreated, createResponse{Data: publicAccount{
			Name:     account.Name,
			AuthType: account.AuthType,
		}})
	}
}

func respondAccountError(ctx *gin.Context, err error) {
	switch {
	case err == types.ErrAccountStillReferenced:
		helpers.RespondError(ctx, http.StatusConflict, "account_in_use", err.Error())
	case err == types.ErrAccountSaveFailed:
		helpers.RespondError(ctx, http.StatusInternalServerError, "internal_error", err.Error())
	default:
		helpers.RespondError(ctx, http.StatusInternalServerError, "internal_error", types.ErrAccountSaveFailed.Error())
	}
}
