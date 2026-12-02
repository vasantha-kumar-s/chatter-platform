from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends
from typing import Optional
import json

from chat_service.models import Message
from chat_service.connection_manager import manager
from shared.auth.jwt import decode_access_token, get_current_user_id
from shared.kafka.producer import send_message

router = APIRouter()

async def get_current_user_ws(token: str) -> Optional[int]:
    payload = decode_access_token(token)
    if not payload or "sub" not in payload:
        return None
    try:
        return int(payload["sub"])
    except (TypeError, ValueError):
        return None

@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str):
    user_id = await get_current_user_ws(token)
    if not user_id:
        await websocket.close(code=1008)
        return

    await manager.connect(websocket, user_id)

    try:
        while True:
            data = await websocket.receive_text()
            try:
                message_data = json.loads(data)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"error": "Invalid JSON format"}))
                continue

            if not isinstance(message_data, dict):
                await websocket.send_text(json.dumps({"error": "Message payload must be a JSON object"}))
                continue

            # Expected schema: {"receiver_id": 12, "content": "hello", "type": "text", "file_url": null}
            raw_receiver_id = message_data.get("receiver_id")
            try:
                receiver_id = int(raw_receiver_id) if raw_receiver_id is not None else None
            except (TypeError, ValueError):
                receiver_id = None

            content = str(message_data.get("content", ""))
            msg_type = str(message_data.get("type", "text"))
            file_url = message_data.get("file_url")

            if not receiver_id or (not content.strip() and not file_url):
                continue

            # 1. Save to MongoDB
            new_message = Message(
                sender_id=user_id,
                receiver_id=receiver_id,
                content=content,
                message_type=msg_type,
                file_url=file_url
            )
            await new_message.insert()

            msg_dict = {
                "id": str(new_message.id),
                "sender_id": user_id,
                "receiver_id": receiver_id,
                "content": content,
                "type": msg_type,
                "file_url": file_url,
                "timestamp": str(new_message.timestamp)
            }

            # 2. Attempt local delivery to receiver
            delivered = await manager.send_personal_message(msg_dict, receiver_id)

            # 3. Echo the message locally to the sender so their UI updates
            await manager.send_personal_message(msg_dict, user_id)

            # 4. If receiver is not connected locally, emit Kafka event
            if not delivered:
                try:
                    await send_message("message_sent", msg_dict)
                except Exception as kafka_err:
                    print(f"Kafka publish failed for message_sent: {kafka_err}")

    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"Unexpected WebSocket error for user {user_id}: {e}")
    finally:
        await manager.disconnect(user_id, websocket)

@router.get("/history/{user_id}")
async def get_history(user_id: int, current_user_id: int = Depends(get_current_user_id)):
    # Retrieve messages strictly between the authenticated user and target user_id
    messages = await Message.find(
        {
            "$or": [
                {"sender_id": user_id, "receiver_id": current_user_id},
                {"sender_id": current_user_id, "receiver_id": user_id}
            ]
        }
    ).sort("timestamp").to_list()
    
    result = []
    for m in messages:
        result.append({
            "id": str(m.id),
            "sender_id": m.sender_id,
            "receiver_id": m.receiver_id,
            "content": m.content,
            "type": m.message_type,
            "file_url": m.file_url,
            "timestamp": str(m.timestamp)
        })
    return result

@router.get("/presence/{user_id}")
async def get_presence(user_id: int, current_user_id: int = Depends(get_current_user_id)):
    is_online = await manager.is_user_online(user_id)
    return {"user_id": user_id, "status": "online" if is_online else "offline"}

@router.get("/conversations")
async def get_conversations(current_user_id: int = Depends(get_current_user_id)):
    messages = await Message.find(
        {"$or": [{"sender_id": current_user_id}, {"receiver_id": current_user_id}]}
    ).to_list()
    partner_ids = set()
    for m in messages:
        if m.sender_id != current_user_id:
            partner_ids.add(m.sender_id)
        if m.receiver_id != current_user_id:
            partner_ids.add(m.receiver_id)
    return list(partner_ids)
