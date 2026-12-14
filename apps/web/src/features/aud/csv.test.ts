// FN-AUD-05: counting RFC 4180 records (the file's events against the view's total).
import { describe, expect, it } from "vitest";

import { countRecords } from "./csv";

describe("RFC 4180 record count", () => {
  it("counts CRLF-terminated records, with or without a final line break", () => {
    expect(countRecords("a,b\r\n1,2\r\n")).toBe(2);
    expect(countRecords("a,b\r\n1,2")).toBe(2);
    expect(countRecords("a,b\n1,2\n3,4\n")).toBe(3);
  });

  it("does not split quoted fields holding commas, quotes or line breaks", () => {
    const text = 'h1,h2\r\n1,"{""before"":null,""after"":{""ref"":""А-17""}}"\r\n2,"x\r\ny"\r\n';
    expect(countRecords(text)).toBe(3);
  });

  it("counts an empty text as no records and refuses an unterminated quote", () => {
    expect(countRecords("")).toBe(0);
    expect(() => countRecords('h\r\n"open')).toThrow(SyntaxError);
  });
});
