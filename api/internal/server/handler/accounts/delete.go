package accounts

import (
	"encoding/json"
	"io"
	"net/http"

	"github.com/gin-gonic/gin"
	"github.com/vlab-research/vlab/api/internal/helpers"
	"github.com/vlab-research/vlab/api/internal/server/middleware/auth"
	"github.com/vlab-research/vlab/api/internal/storage"
	"github.com/vlab-research/vlab/api/internal/types"
)

// Gin handler used to delete an account object in the db
// Name and authType are required in the body of the request due to the interface of the account resource
func DeleteHandler(r storage.Repositories) gin.HandlerFunc {
	return func(ctx *gin.Context) {
		b, err := io.ReadAll(ctx.Request.Body)
		if err != nil {
			helpers.RespondError(ctx, http.StatusBadRequest, "invalid_request", "The request body could not be read")
			return
		}
		var a types.Account
		err = json.Unmarshal(b, &a)
		if err != nil {
			helpers.RespondError(ctx, http.StatusBadRequest, "invalid_request", "The request body is not a valid account")
			return
		}
		uid := auth.GetUserIdFrom(ctx)
		a.UserID = uid

		err = r.Account.Delete(ctx, a)
		if err != nil {
			switch err {
			case types.ErrAccountDoesNotExist:
				helpers.RespondError(ctx, http.StatusNotFound, "not_found", err.Error())
			case types.ErrAccountStillReferenced:
				helpers.RespondError(ctx, http.StatusConflict, "account_in_use", err.Error())
			case types.ErrAccountSaveFailed:
				helpers.RespondError(ctx, http.StatusInternalServerError, "internal_error", err.Error())
			default:
				helpers.RespondError(ctx, http.StatusInternalServerError, "internal_error", types.ErrAccountSaveFailed.Error())
			}
			return
		}
		ctx.Status(http.StatusNoContent)
	}
}
