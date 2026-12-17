// FN-CFG-01 configuration draft editor, the schema-driven core (TSK-CFG-01-U; DATA-02, INV-12,
// DEC-029). Pure functions over the config/1 JSON Schema served by GET /api/v1/config/schema.
//
// No value is ever invented here. A section that is NOT_SET opens with every field empty: no
// number, no yes/no answer, no choice and no list item is filled in for the technician
// (`blank`). A section is saved only when every field has a value (`build`); the server then
// checks the whole document against config/1 and its cross-field rules and answers the places
// it refuses as JSON pointers (CONFIG_SCHEMA), which the editor marks.
//
// The schema subset used by config/1: objects (all properties required, nothing else), arrays
// (minItems / maxItems), strings, numbers, integers, booleans, enums, and the section wrapper
// anyOf [{const: "NOT_SET"}, <type>].

export const NOT_SET = "NOT_SET";

export type Schema = {
  type?: string;
  enum?: readonly unknown[];
  const?: unknown;
  anyOf?: readonly Schema[];
  properties?: Readonly<Record<string, Schema>>;
  required?: readonly string[];
  items?: Schema;
  minItems?: number;
  maxItems?: number;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
};

/** Editor state: text for strings and numbers (as typed), null for an unanswered choice. */
export type Edit =
  | { kind: "text"; raw: string }
  | { kind: "bool"; value: boolean | null }
  | { kind: "enum"; value: string | null }
  | { kind: "object"; fields: Record<string, Edit> }
  | { kind: "array"; items: Edit[] };

export type Problem = { pointer: string; reason: "missing" | "number" | "integer" };

export type Built = { ok: true; value: unknown } | { ok: false; problems: Problem[] };

/** The typed branch of a section schema (the one that is not the NOT_SET constant). */
export function typedBranch(section: Schema): Schema {
  const branch = section.anyOf?.find((s) => s.const !== NOT_SET);
  return branch ?? section;
}

type Shape = "enum" | "bool" | "integer" | "number" | "string" | "object" | "array";

export function shapeOf(schema: Schema): Shape {
  if (schema.enum !== undefined) return "enum";
  switch (schema.type) {
    case "boolean":
      return "bool";
    case "integer":
    case "number":
    case "string":
    case "object":
    case "array":
      return schema.type;
    default:
      throw new TypeError(`unsupported schema type ${String(schema.type)}`);
  }
}

/** Fixed-length arrays (vectors) have exactly one length; others grow and shrink. */
export function fixedLength(schema: Schema): number | null {
  return schema.minItems !== undefined && schema.minItems === schema.maxItems
    ? schema.minItems
    : null;
}

export function propertyNames(schema: Schema): string[] {
  return Object.keys(schema.properties ?? {});
}

/** Empty editor state for `schema`: nothing chosen, nothing typed. */
export function blank(schema: Schema): Edit {
  switch (shapeOf(schema)) {
    case "enum":
      return { kind: "enum", value: null };
    case "bool":
      return { kind: "bool", value: null };
    case "object":
      return {
        kind: "object",
        fields: Object.fromEntries(
          propertyNames(schema).map((name) => [name, blank(schema.properties![name]!)]),
        ),
      };
    case "array": {
      // one empty row to type into; a vector gets all of its places, empty
      const n = fixedLength(schema) ?? 1;
      return { kind: "array", items: Array.from({ length: n }, () => blank(schema.items!)) };
    }
    default:
      return { kind: "text", raw: "" };
  }
}

/** Editor state holding a stored value (a value the server accepted earlier). */
export function fromValue(schema: Schema, value: unknown): Edit {
  switch (shapeOf(schema)) {
    case "enum":
      return { kind: "enum", value: typeof value === "string" ? value : null };
    case "bool":
      return { kind: "bool", value: typeof value === "boolean" ? value : null };
    case "object": {
      const obj = (value ?? {}) as Record<string, unknown>;
      return {
        kind: "object",
        fields: Object.fromEntries(
          propertyNames(schema).map((name) => [
            name,
            name in obj
              ? fromValue(schema.properties![name]!, obj[name])
              : blank(schema.properties![name]!),
          ]),
        ),
      };
    }
    case "array":
      return {
        kind: "array",
        items: (Array.isArray(value) ? value : []).map((item) => fromValue(schema.items!, item)),
      };
    default:
      return { kind: "text", raw: value === undefined || value === null ? "" : String(value) };
  }
}

const INTEGER = /^-?\d+$/;
const NUMBER = /^-?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;

/** The value of the editor state, or every place that is empty or not a number. */
export function build(schema: Schema, edit: Edit, pointer = ""): Built {
  const problems: Problem[] = [];
  const value = collect(schema, edit, pointer, problems);
  return problems.length === 0 ? { ok: true, value } : { ok: false, problems };
}

function collect(schema: Schema, edit: Edit, pointer: string, problems: Problem[]): unknown {
  const shape = shapeOf(schema);
  if (edit.kind === "bool" || edit.kind === "enum") {
    if (edit.value === null) problems.push({ pointer, reason: "missing" });
    return edit.value;
  }
  if (edit.kind === "object") {
    const out: Record<string, unknown> = {};
    for (const name of propertyNames(schema)) {
      out[name] = collect(
        schema.properties![name]!,
        edit.fields[name]!,
        `${pointer}/${name}`,
        problems,
      );
    }
    return out;
  }
  if (edit.kind === "array") {
    if (edit.items.length === 0) problems.push({ pointer, reason: "missing" });
    return edit.items.map((item, i) => collect(schema.items!, item, `${pointer}/${i}`, problems));
  }
  const raw = edit.raw.trim();
  if (shape === "string") {
    if (edit.raw === "") problems.push({ pointer, reason: "missing" });
    return edit.raw; // strings are sent as typed; the server applies the length and pattern
  }
  if (raw === "") {
    problems.push({ pointer, reason: "missing" });
    return null;
  }
  if (shape === "integer" ? !INTEGER.test(raw) : !NUMBER.test(raw)) {
    problems.push({ pointer, reason: shape === "integer" ? "integer" : "number" });
    return null;
  }
  return Number(raw);
}

/** Does a refused JSON pointer concern the field at `pointer` (itself or a place inside it)? */
export function concerns(refused: string, pointer: string): boolean {
  return refused === pointer || refused.startsWith(`${pointer}/`);
}
