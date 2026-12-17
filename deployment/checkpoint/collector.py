"""One disposable collector bound only to the lease's Unix socket."""

import os

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from atlas.prophylaxis.errors import ProphylaxisExecutionError
from atlas.vpn.collector_app import collect, execution_error_handler

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_exception_handler(ProphylaxisExecutionError, execution_error_handler)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _exc: RequestValidationError):
    # FastAPI's default validation response may echo the submitted credentials.
    return JSONResponse(status_code=422, content={"error": {"code": "collector_invalid_request"}})


app.post("/execute")(collect)


if __name__ == "__main__":
    # Uvicorn sets the socket permissions separately. Preserve owner traversal
    # on private Runner directories, including HOME/.ssh and local-tmp.
    os.umask(0o077)
    uvicorn.run(app, uds="/lease/http", access_log=False, log_level="critical")
