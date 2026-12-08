from fastapi import FastAPI

app = FastAPI(title="TieOut")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
