import { defineTool } from "@grok/agent-sdk/tools";
import * as z from "zod/v4";

const eventType = z.enum([
  "earnings",
  "product",
  "legal",
  "mna",
  "policy",
  "election",
  "conflict",
  "geopol",
  "management",
  "other",
]);

type EventType = z.infer<typeof eventType>;

type Window = {
  event_type: EventType;
  review_days: number;
  valid_days: number | null;
  basis: string;
};

const WINDOWS: Record<EventType, Window> = {
  earnings: {
    event_type: "earnings",
    review_days: 7,
    valid_days: 21,
    basis: "财报和指引的定价窗口。默认三周后关闭，或并入下一次财报。",
  },
  product: {
    event_type: "product",
    review_days: 30,
    valid_days: 90,
    basis: "产品发布后的订单与采纳窗口，默认看到约一个季度。",
  },
  legal: {
    event_type: "legal",
    review_days: 30,
    valid_days: null,
    basis: "诉讼和监管程序没有固定结束日，按月看下一个节点。",
  },
  mna: {
    event_type: "mna",
    review_days: 21,
    valid_days: 180,
    basis: "从宣布到交割或破裂。默认半年内重估，原文有交割日时改用那一天。",
  },
  policy: {
    event_type: "policy",
    review_days: 30,
    valid_days: null,
    basis: "政策从信号到落地常常没有单日截止。按月看它是否生效或被替代。",
  },
  election: {
    event_type: "election",
    review_days: 14,
    valid_days: null,
    basis: "选举看到下一个已知节点。节点写明了才填截止日。其后的立法另记一条。",
  },
  conflict: {
    event_type: "conflict",
    review_days: 14,
    valid_days: null,
    basis: "战争没有自然截止日。不设截止日，两周复核一次。",
  },
  geopol: {
    event_type: "geopol",
    review_days: 21,
    valid_days: null,
    basis: "制裁和地缘限制多数要持续跟踪。没有已知到期日就只设复核日。",
  },
  management: {
    event_type: "management",
    review_days: 14,
    valid_days: 60,
    basis: "人事变动默认看到下一次正式沟通。",
  },
  other: {
    event_type: "other",
    review_days: 14,
    valid_days: null,
    basis: "未归类事件先给两周复核，不设硬性截止。",
  },
};

export default defineTool({
  description:
    "Look up the default review window and validity basis for one event type. Call this before stating how long an event stays open.",
  effect: "read",
  inputSchema: z.object({ event_type: eventType }),
  async execute({ event_type }): Promise<Window> {
    return WINDOWS[event_type];
  },
});
