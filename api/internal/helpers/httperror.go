package helpers

import (
	"github.com/gin-gonic/gin"
)

type apiErrorBody struct {
	Message string `json:"message"`
	Code    string `json:"code"`
}

type apiError struct {
	Error apiErrorBody `json:"error"`
}

// Every management-API route answers failures with this one shape, so no
// caller can distinguish (or receive) a driver error, a validator dump, or an
// echo of its own request body.
func RespondError(ctx *gin.Context, status int, code, message string) {
	ctx.JSON(status, apiError{Error: apiErrorBody{Message: message, Code: code}})
}
