import json
import asyncio
from typing import Callable, Awaitable
from aiokafka import AIOKafkaConsumer
from aiokafka.errors import KafkaConnectionError
from shared.config import settings

class KafkaAsyncConsumer:
    def __init__(self, topic: str, group_id: str):
        self.topic = topic
        self.group_id = group_id
        self.consumer = None

    async def start(self, handler: Callable[[dict], Awaitable[None]], max_retries: int = 12, retry_delay: int = 5):
        for attempt in range(1, max_retries + 1):
            self.consumer = AIOKafkaConsumer(
                self.topic,
                bootstrap_servers=settings.kafka_bootstrap_servers,
                group_id=self.group_id,
                value_deserializer=lambda m: json.loads(m.decode('utf-8'))
            )
            try:
                await self.consumer.start()
                break
            except KafkaConnectionError as exc:
                await self.consumer.stop()
                if attempt == max_retries:
                    raise
                print(f"Kafka not ready (attempt {attempt}/{max_retries}): {exc}. Retrying in {retry_delay}s...")
                await asyncio.sleep(retry_delay)

        try:
            async for msg in self.consumer:
                try:
                    await handler(msg.value)
                except Exception as exc:
                    print(f"Error processing Kafka message on topic '{self.topic}': {exc}")
        finally:
            await self.consumer.stop()
