#!/usr/bin/env python3
"""validate-kafka: the 4 planned topics exist with 3 partitions and the planned retention, and a
produce/consume round trip works on a throwaway topic fw.validation.<timestamp> (deleted afterwards)."""
import pathlib
import sys
import time
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts" / "validation"))
from fwcheck import FAIL, PASS, Suite, check, kafka_bootstrap, named  # noqa: E402

from confluent_kafka import Consumer, KafkaException, Producer, TopicPartition  # noqa: E402
from confluent_kafka.admin import AdminClient, ConfigResource, NewTopic  # noqa: E402

DAY_MS = 86_400_000
# docs/PLAN.md section 2: 3 partitions, replication 1; fares.raw 30 days, fares.dlq 90 days.
# The two topics the plan does not name follow redpanda/create-topics.sh.
EXPECTED = {
    "fares.raw": 30 * DAY_MS,
    "fares.normalized": 30 * DAY_MS,
    "fares.dlq": 90 * DAY_MS,
    "insights.generated": 90 * DAY_MS,
}
PARTITIONS = 3
VALIDATION_PREFIX = "fw.validation."


def admin() -> AdminClient:
    return AdminClient({"broker.address.family": "v4", "bootstrap.servers": kafka_bootstrap(), "socket.timeout.ms": 10000})


@named("kafka.broker")
def broker():
    md = admin().list_topics(timeout=10)
    return PASS("kafka.broker", f"AdminClient({kafka_bootstrap()}).list_topics()",
                f"{len(md.brokers)} broker(s), {len(md.topics)} topics, cluster_id={md.cluster_id}")


@named("kafka.topics")
def topics():
    a = admin()
    md = a.list_topics(timeout=10)
    out = []
    present = [t for t in EXPECTED if t in md.topics]
    for t in EXPECTED:
        if t not in md.topics:
            out.append(FAIL(f"kafka.topic.{t}", f"AdminClient.list_topics() [{t}]", "topic missing"))
            continue
        n = len(md.topics[t].partitions)
        out.append(check(f"kafka.topic.{t}.partitions", n == PARTITIONS, f"AdminClient.list_topics() [{t}]", f"partitions={n} (want {PARTITIONS})"))
    if present:
        futs = a.describe_configs([ConfigResource(ConfigResource.Type.TOPIC, t) for t in present])
        for res, fut in futs.items():
            cfg = fut.result(timeout=10)
            got = int(cfg["retention.ms"].value)
            want = EXPECTED[res.name]
            out.append(check(f"kafka.topic.{res.name}.retention", got == want, f"AdminClient.describe_configs({res.name})",
                             f"retention.ms={got} ({got / DAY_MS:g} d), want {want} ({want / DAY_MS:g} d)"))
    return out


@named("kafka.roundtrip")
def roundtrip():
    a = admin()
    topic = f"{VALIDATION_PREFIX}{int(time.time() * 1000)}"
    out = []
    a.create_topics([NewTopic(topic, num_partitions=1, replication_factor=1)])[topic].result(timeout=15)
    try:
        payload = f"fw-validation-{uuid.uuid4()}".encode()
        p = Producer({"broker.address.family": "v4", "bootstrap.servers": kafka_bootstrap(), "acks": "all"})
        delivered = {}
        p.produce(topic, key=b"fw-validation", value=payload, on_delivery=lambda err, msg: delivered.update(err=err, off=msg.offset()))
        p.flush(15)
        if delivered.get("err") or "off" not in delivered:
            return FAIL("kafka.roundtrip", f"produce to {topic}", f"delivery failed: {delivered.get('err')}")
        c = Consumer({"broker.address.family": "v4", "bootstrap.servers": kafka_bootstrap(), "group.id": f"fw-validation-{uuid.uuid4().hex[:8]}",
                      "auto.offset.reset": "earliest", "enable.auto.commit": False})
        try:
            c.assign([TopicPartition(topic, 0, 0)])
            got, deadline = None, time.monotonic() + 20
            while got is None and time.monotonic() < deadline:
                m = c.poll(1.0)
                if m is not None and not m.error():
                    got = m.value()
        finally:
            c.close()
        out.append(check("kafka.roundtrip", got == payload, f"produce+consume on {topic}",
                         f"offset={delivered['off']} echoed={'match' if got == payload else got!r}"))
    finally:
        try:
            a.delete_topics([topic])[topic].result(timeout=15)
            gone = topic not in admin().list_topics(timeout=10).topics
            out.append(check("kafka.roundtrip.cleanup", gone, f"delete topic {topic}", "deleted" if gone else "still listed"))
        except KafkaException as e:
            out.append(FAIL("kafka.roundtrip.cleanup", f"delete topic {topic}", str(e)))
    return out


CHECKS = [broker, topics, roundtrip]
SUITE = Suite("validate-kafka", CHECKS)

if __name__ == "__main__":
    sys.exit(SUITE.main())
