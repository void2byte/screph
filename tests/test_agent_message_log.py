"""ADR-051: what an agent may do with the messages it has read, however events interleave."""

from __future__ import annotations

from collections import deque
import copy
import pickle
import random

import pytest

from ai_agent.conversations.message_log import (
    ANSWERED, DELIVERED, DONE, QUESTION, QUEUED, RECEIVED, WITHDRAWN, WORKING,
    MessageLog, MessageRefused, Notice,
)


class Agent:
    """Drives a log the way the program does; ``cursor`` is the one the agent holds."""

    def __init__(self):
        self.log = MessageLog("k7m2q9")
        self.cursor = None
        self.keys = 0

    def do(self, command, *args, **kwargs):
        row = getattr(self.log, command)(*args, **kwargs)
        if row is not None:
            self.log.apply(row)
        return row

    def inbox(self, *, cursor="held", lost=False):
        after = self.cursor if cursor == "held" else cursor
        if after is not None:
            self.do("confirm", after)
        events = self.log.events(after)
        self.do("deliver", [item.id for item in events if not isinstance(item, Notice)])
        if not lost:
            self.cursor = max([self.log.read] + [item.place for item in events])
        return [item.kind if isinstance(item, Notice) else item.number for item in events]

    def reply(self, outcome, message_id=""):
        self.keys += 1
        return self.do("reply", outcome, key=str(self.keys), digest="", message_id=message_id)

    def state(self, message_id):
        return self.log.messages[message_id].state

    def refusal(self, command, *args, **kwargs):
        with pytest.raises(MessageRefused) as refused:
            self.do(command, *args, **kwargs)
        return refused.value.code


@pytest.fixture
def agent():
    return Agent()


def test_a_lost_answer_does_not_lose_the_message(agent):
    agent.do("send")
    assert agent.inbox(lost=True) == [1]
    assert agent.state("k7m2q9-1") == DELIVERED
    assert agent.inbox() == [1]
    assert agent.log.pending() == {"new": 1, "working": 0, "events": 0}

    assert agent.inbox() == []
    assert agent.state("k7m2q9-1") == RECEIVED
    assert agent.inbox(cursor=None) == [1]  # a chat without memory sees the request again


def test_a_queued_message_can_be_replaced_and_a_given_one_cannot(agent):
    agent.do("send")
    agent.do("edit", "k7m2q9-1")
    agent.inbox()
    assert agent.refusal("edit", "k7m2q9-1") == "message_delivered"


def test_a_message_withdrawn_from_the_queue_never_reaches_the_agent(agent):
    agent.do("send")
    agent.do("withdraw", "k7m2q9-1")
    assert agent.inbox(cursor=None) == []
    assert agent.log.pending() == {"new": 0, "working": 0, "events": 0}


def test_a_withdrawal_stops_changes_until_the_agent_has_read_it(agent):
    agent.do("open_task", "own")
    agent.do("send")
    agent.inbox()
    agent.do("withdraw", "k7m2q9-1")

    assert agent.log.pending()["events"] == 1
    assert agent.refusal("check_change", "own") == "message_withdrawn"
    assert agent.inbox() == ["withdrawn"]
    assert agent.refusal("check_change", "own") == "message_withdrawn"
    agent.inbox()
    agent.log.check_change("own")  # the task was begun before the message and goes on


def test_the_task_of_a_withdrawn_message_ends_with_it(agent):
    agent.do("send")
    agent.inbox()
    agent.do("open_task", "t1", "k7m2q9-1")
    row = agent.do("withdraw", "k7m2q9-1")

    assert row["closes"] == "t1" and agent.log.task is None
    assert agent.refusal("open_task", "t2", "k7m2q9-1") == "message_withdrawn"
    agent.reply(DONE, "k7m2q9-1")
    assert agent.state("k7m2q9-1") == WITHDRAWN


def test_a_task_that_has_moved_on_outlives_the_withdrawal(agent):
    agent.do("send")
    agent.do("send")
    agent.inbox()
    agent.do("open_task", "t1", "k7m2q9-1")
    agent.reply(WORKING, "k7m2q9-2")
    assert agent.do("withdraw", "k7m2q9-1")["closes"] == ""
    assert agent.log.task.current == "k7m2q9-2"


def test_stop_withdraws_what_is_in_work_and_holds_the_rest(agent):
    for _ in range(3):
        agent.do("send")
    agent.inbox()
    agent.do("open_task", "t1", "k7m2q9-1")
    agent.do("stop")

    assert [agent.state(f"k7m2q9-{number}") for number in (1, 2, 3)] == [WITHDRAWN, DELIVERED, DELIVERED]
    assert agent.log.pending() == {"new": 0, "working": 0, "events": 1}
    assert agent.refusal("open_task", "t2") == "agent_stopped"
    assert agent.inbox() == ["stopped"]
    assert agent.do("stop") is None

    agent.do("resume")
    assert agent.inbox() == ["resumed", 2, 3]


def test_stop_without_a_named_message_withdraws_everything_the_agent_had(agent):
    agent.do("send")
    agent.do("open_task", "own")
    agent.inbox()
    agent.do("changed", "own")
    agent.do("send")
    agent.inbox()
    agent.do("stop")
    # The change could only be for the first one; the second came later and waits.
    assert agent.state("k7m2q9-1") == WITHDRAWN and agent.state("k7m2q9-2") == DELIVERED


def test_a_new_message_lets_a_stopped_agent_go_on_with_what_waited(agent):
    agent.do("send")
    agent.do("stop")
    agent.do("send")
    assert agent.log.stopped is False
    assert agent.inbox() == ["stopped", "resumed", 1, 2]


def test_the_answer_to_a_question_closes_it_and_a_withdrawn_answer_opens_it_again(agent):
    agent.do("send")
    agent.inbox()
    agent.reply(QUESTION, "k7m2q9-1")
    question = agent.log.questions["k7m2q9-2"]
    assert agent.state("k7m2q9-1") == ANSWERED and question.open

    agent.do("send")  # an ordinary message, even "yes", is not an answer
    assert question.open
    agent.do("send", answers="k7m2q9-2")
    assert not question.open and agent.refusal("send", answers="k7m2q9-2") == "question_closed"
    agent.do("withdraw", "k7m2q9-4")
    assert question.open

    agent.reply(DONE, "k7m2q9-1")
    assert not question.open


def test_a_refused_action_ends_its_message_and_an_applied_one_does_not(agent):
    agent.do("send")
    agent.inbox()
    agent.do("open_task", "t1", "k7m2q9-1")
    agent.do("decide", "t1", applied=True)
    assert agent.state("k7m2q9-1") == RECEIVED and agent.log.task is not None
    agent.do("decide", "t1", applied=False)
    assert agent.state("k7m2q9-1") == WITHDRAWN and agent.log.task is None
    assert agent.inbox() == ["decision", "decision"]
    assert agent.inbox() == []
    assert agent.inbox(cursor=None) == []  # a refused request is not offered to a new chat


def test_a_repeated_reply_is_recorded_once(agent):
    agent.do("send")
    agent.inbox()
    first = agent.do("reply", DONE, key="same", digest="a", message_id="k7m2q9-1")
    assert agent.do("reply", DONE, key="same", digest="a", message_id="k7m2q9-1") is None
    assert agent.log.replies["same"][1] == first["id"]
    assert agent.refusal("reply", DONE, key="same", digest="b") == "idempotency_conflict"
    assert agent.refusal("reply", DONE, key="other", digest="", message_id="k7m2q9-9") == "message_unknown"


def test_a_returning_agent_sees_which_tasks_changed_the_project(agent):
    agent.do("open_task", "before")
    agent.do("changed", "before")
    agent.do("send")
    agent.inbox()
    message = agent.log.messages["k7m2q9-1"]
    assert agent.log.tasks_since(message) == []

    assert agent.do("changed", "before") is not None
    assert agent.do("changed", "before") is None  # one row says it for every next change
    assert [task.id for task in agent.log.tasks_since(message)] == ["before"]


def test_rows_folded_again_give_the_same_state(agent):
    rows = []
    apply = agent.log.apply
    agent.log.apply = lambda row: (rows.append(pickle.loads(pickle.dumps(row))), apply(row))
    agent.do("take", "a" * 32, "claude-code")
    agent.do("send")
    agent.inbox()
    agent.do("open_task", "t1", "k7m2q9-1")
    agent.do("changed", "t1")
    agent.reply(QUESTION, "k7m2q9-1")
    agent.do("send", answers="k7m2q9-2")
    agent.do("stop")
    agent.do("resume")
    del agent.log.apply

    again = MessageLog("k7m2q9")
    for row in rows:
        again.apply(row)
    assert vars(again) == vars(agent.log)
    again.apply({"row": again.row + 1, "event": "from_a_newer_program"})
    assert again.pending() == agent.log.pending()


# -- any order of events: an honest agent acts on what it has read, answers can be lost

class World:
    def __init__(self):
        self.agent = Agent()
        self.known = set()    # messages the agent remembers
        self.revoked = set()  # withdrawals it has read
        self.worked = set()   # what it has really changed the project for

    def key(self):
        """What the rules can still tell apart: no row numbers, only before or after a reading."""
        log, cursor = self.agent.log, self.agent.cursor or (-1, 0)
        task = log.task
        last = max((row for row, _ in task.changed_rows), default=0) if task else 0
        return (
            tuple((item.state, item.taken_row > 0, item.begun, item.place > cursor,
                   bool(task) and item.delivered_row > last) for item in log.messages.values()),
            log.stopped, self.agent.cursor is None, cursor > log.read,
            frozenset((item, notice.place > cursor) for notice in log.notices if notice.place > log.read
                      for item in notice.withdrawn),
            task and (task.opened_for, task.current, frozenset(message for _, message in task.changed_rows)),
            frozenset(self.known), frozenset(self.revoked), frozenset(self.worked))

    def moves(self, limit):
        """Everything the person can do and an honest agent would do now."""
        log = self.agent.log
        if len(log.messages) < limit:
            yield "send", ""
        yield ("resume" if log.stopped else "stop"), ""
        yield from (("withdraw", item.id) for item in log.messages.values() if item.open)
        yield from (("inbox", ""), ("inbox_lost", ""))
        if self.known or self.agent.cursor:
            yield "forget", ""
        todo = [item for item in self.known - self.revoked if log.messages[item].state != ANSWERED]
        if log.task is None:
            yield from (("open", item) for item in ["", *sorted(todo)])
        else:
            yield "finish", ""
        for item in sorted(todo):
            yield from (("working", item), ("done", item))
            if log.task is not None and log.task.current in ("", item):
                yield "change", item

    def make(self, kind, message):
        """False when the program refuses."""
        agent, log = self.agent, self.agent.log
        stopped = log.stopped
        try:
            if kind in ("send", "stop", "resume"):
                agent.do(kind)
            elif kind == "withdraw":
                agent.do(kind, message)
            elif kind == "inbox":
                after = agent.cursor
                agent.inbox()
                for item in log.events(after):
                    if isinstance(item, Notice):
                        self.revoked |= set(item.withdrawn)
                    else:
                        self.known.add(item.id)
            elif kind == "inbox_lost":
                agent.inbox(lost=True)
            elif kind == "forget":
                agent.cursor, self.known, self.revoked = None, set(), set()
            elif kind == "open":
                agent.do("open_task", f"t{log.row}", message)
                assert not stopped, "a new task after Stop"
            elif kind == "finish":
                agent.do("end_task", log.task.id, "finished")
            elif kind == "change":
                log.check_change(log.task.id)
                assert not stopped, "a change after Stop"
                assert log.messages[message].state != WITHDRAWN, "a change for a withdrawn message"
                agent.do("changed", log.task.id)
                self.worked.add(message)
            else:
                agent.reply(WORKING if kind == "working" else DONE, message)
                if kind == "done":
                    self.worked.discard(message)
        except MessageRefused:
            return False
        if kind == "stop":
            assert not [item for item in self.worked if log.messages[item].open], \
                "work begun before Stop would be offered again"
        return True

    def assert_agent_can_finish_alone(self):
        """No open message is stuck: reading and working through them answers them all."""
        world = copy.deepcopy(self)
        agent, log = world.agent, world.agent.log
        if log.stopped:
            return
        while world.make("inbox", "") and log.events(agent.cursor):
            pass
        assert world.make("inbox", "")  # confirms what the last reading gave
        for message in [item.id for item in log.messages.values() if item.open]:
            assert message in world.known, "an open message was never offered"
            assert world.make("working" if log.task else "open", message)
            assert world.make("change", message), "an open message that can no longer be carried out"
            assert world.make("done", message)
        assert log.pending() == {"new": 0, "working": 0, "events": 0}


def test_every_order_of_events_for_one_message():
    seen, queue = set(), deque([World()])
    while queue:
        world = queue.popleft()
        world.assert_agent_can_finish_alone()
        for move in world.moves(limit=1):
            after = copy.deepcopy(world)
            if after.make(*move) and after.key() not in seen:
                seen.add(after.key())
                queue.append(after)
    assert len(seen) > 100


def test_long_histories_of_several_messages():
    choice = random.Random(51)
    for _ in range(60):
        world = World()
        for step in range(50):
            world.make(*choice.choice(list(world.moves(limit=4))))
            if step % 10 == 9:
                world.assert_agent_can_finish_alone()
