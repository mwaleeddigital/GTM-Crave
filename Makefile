demo:     ## regenerate the org and run everything
	python -m carve.pipeline demo
test:
	python -m pytest -q
serve:    ## the Clay webhook on :8080
	uvicorn carve.api:build_app --factory --port 8080
console:  ## the console on :8000
	cd console && python -m http.server 8000
