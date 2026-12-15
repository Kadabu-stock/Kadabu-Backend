"""AWS Lambda WSGI entrypoint for Kadabu Central Log (API Gateway HTTP API v2)."""

from apig_wsgi import make_lambda_handler

from wsgi import app

handler = make_lambda_handler(app, binary_support=True)

