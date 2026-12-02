import asyncio
import os
from contextlib import asynccontextmanager
import httpx
import websockets
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator

# Service Map
SERVICES = {
    "auth": os.getenv("AUTH_SERVICE_URL", "http://localhost:8001"),
    "chat": os.getenv("CHAT_SERVICE_URL", "http://localhost:8002"),
    "files": os.getenv("FILE_SERVICE_URL", "http://localhost:8003"),
}

HOP_BY_HOP_HEADERS = {"content-length", "content-encoding", "transfer-encoding", "connection"}

client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global client
    client = httpx.AsyncClient(timeout=30.0)
    yield
    if client is not None:
        await client.aclose()


app = FastAPI(title="API Gateway", lifespan=lifespan)

Instrumentator().instrument(app).expose(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_http_client() -> httpx.AsyncClient:
    global client
    if client is None:
        client = httpx.AsyncClient(timeout=30.0)
    return client


async def forward_request(request: Request, service_url: str):
    # Strip the /api/v1 prefix since microservices expect /auth, /chat, etc.
    stripped_path = request.url.path.replace("/api/v1", "", 1)
    url = f"{service_url}{stripped_path}"
    if request.url.query:
        url += f"?{request.url.query}"
    
    body = await request.body()
    
    # Exclude fragile browser headers that httpx manages natively
    forward_headers = {}
    for k, v in request.headers.items():
        if k.lower() not in ["host", "content-length", "connection", "accept-encoding"]:
            forward_headers[k] = v

    http_client = get_http_client()
    req = http_client.build_request(
        method=request.method,
        url=url,
        headers=forward_headers,
        content=body
    )

    try:
        response = await http_client.send(req)
    except httpx.RequestError as exc:
        return Response(
            content=f'{{"detail":"Upstream service unavailable: {exc}"}}',
            status_code=502,
            media_type="application/json",
        )

    response_headers = {
        k: v for k, v in response.headers.items() if k.lower() not in HOP_BY_HOP_HEADERS
    }
    return Response(
        content=response.content,
        status_code=response.status_code,
        headers=response_headers
    )

@app.api_route("/api/v1/auth/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_auth(request: Request, path: str):
    return await forward_request(request, SERVICES["auth"])

@app.api_route("/api/v1/chat/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_chat(request: Request, path: str):
    return await forward_request(request, SERVICES["chat"])

@app.api_route("/api/v1/files/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy_files(request: Request, path: str):
    return await forward_request(request, SERVICES["files"])

@app.websocket("/api/v1/chat/ws")
async def proxy_chat_ws(websocket: WebSocket):
    # Proxy WebSocket connection to the Chat Service
    query = websocket.url.query
    chat_base_url = SERVICES["chat"].replace("http://", "ws://").replace("https://", "wss://")
    chat_ws_url = f"{chat_base_url}/chat/ws" + (f"?{query}" if query else "")

    try:
        async with websockets.connect(chat_ws_url) as target_ws:
            await websocket.accept()

            async def forward_to_client():
                try:
                    while True:
                        msg = await target_ws.recv()
                        await websocket.send_text(msg)
                except Exception:
                    pass

            async def forward_to_target():
                try:
                    while True:
                        msg = await websocket.receive_text()
                        await target_ws.send(msg)
                except Exception:
                    pass

            task1 = asyncio.create_task(forward_to_client())
            task2 = asyncio.create_task(forward_to_target())
            
            done, pending = await asyncio.wait(
                [task1, task2],
                return_when=asyncio.FIRST_COMPLETED
            )
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
                
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"Proxy ws error: {e}")
        try:
            await websocket.close(code=1008)
        except Exception:
            pass

@app.get("/health")
async def health_check():
    return {"status": "gateway is running"}
