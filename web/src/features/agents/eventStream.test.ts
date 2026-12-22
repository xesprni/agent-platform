import { expect, it } from "vitest";
import { EventDecoder } from "./eventStream";
it("跨网络分块解析 CRLF，并保留未知事件给界面安全展示", () => {
  const decoder = new EventDecoder();
  expect(
    decoder.push(': heartbeat\r\n\r\ndata: {"id":"1","sequence":1,'),
  ).toEqual([]);
  const events = decoder.push(
    '"type":"new.kind","payload":{"content":"中文"}}\r\n\r\n',
  );
  expect(events).toEqual([
    { id: "1", sequence: 1, type: "new.kind", payload: { content: "中文" } },
  ]);
});
it("同时处理多帧和多行 data", () => {
  const decoder = new EventDecoder();
  expect(
    decoder
      .push(
        'data: {"id":"a",\ndata: "sequence":1,"type":"run.status","payload":{}}\n\ndata: {"id":"b","sequence":2,"type":"error","payload":{}}\n\n',
      )
      .map((item) => item.id),
  ).toEqual(["a", "b"]);
});
it("拒绝无序列号的事件，避免伪造恢复游标", () => {
  expect(() =>
    new EventDecoder().push('data: {"id":"1","type":"x","payload":{}}\n\n'),
  ).toThrow();
});
