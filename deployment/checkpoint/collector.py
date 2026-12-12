import os
import uvicorn
from fastapi import FastAPI
from atlas.vpn.collector_app import CollectorRequest, collect

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.post("/execute")(collect)
os.umask(0o111)
uvicorn.run(app, uds="/lease/http", access_log=False, log_level="critical")
