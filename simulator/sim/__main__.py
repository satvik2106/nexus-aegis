import os

import uvicorn

from sim.app import create_app

uvicorn.run(create_app(os.environ["SERVICE_ROLE"]), host="0.0.0.0", port=8080, log_level="warning", access_log=False)
