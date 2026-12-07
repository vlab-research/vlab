package accounts

import (
	"github.com/gin-gonic/gin"
	"github.com/vlab-research/vlab/api/internal/helpers"
	"github.com/vlab-research/vlab/api/internal/server/middleware/auth"
	"github.com/vlab-research/vlab/api/internal/storage"
	"net/http"
)

type listResponse struct {
	Data       []PublicAccount                `json:"data"`
	Pagination helpers.ListResponsePagination `json:"pagination"`
}

func ListHandler(r storage.Repositories) gin.HandlerFunc {
	return func(ctx *gin.Context) {

		p := helpers.NewPagination()
		err := p.ParseQueryParams(ctx)
		if err != nil {
			helpers.RespondError(ctx, http.StatusBadRequest, "invalid_request", "The pagination parameters are not valid")
			return
		}
		accType := ctx.DefaultQuery("type", "not set")
		accounts, err := r.Account.List(
			ctx,
			p.Cursor,
			p.Number,
			auth.GetUserIdFrom(ctx),
			accType,
		)

		if err != nil {
			helpers.RespondError(ctx, http.StatusInternalServerError, "internal_error", "The accounts could not be listed")
			return
		}

		public := make([]PublicAccount, len(accounts))
		for i, a := range accounts {
			public[i] = newPublicAccount(a)
		}

		var nextCursor *string
		if len(accounts) >= p.Number {
			nextCursor = p.CreateNextCursor()
		}

		ctx.JSON(http.StatusOK, listResponse{
			Data: public,
			Pagination: helpers.ListResponsePagination{
				NextCursor: nextCursor,
			},
		})
	}
}
