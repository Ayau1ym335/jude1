"use client";

// One configuration field, rendered from its config/1 schema (TSK-CFG-01-U). Nothing starts
// filled in: a yes/no question has neither answer chosen, a choice has none selected, a number
// is empty. Places the technician has not completed, and places the server refused, are marked.
import { t } from "../../i18n";
import { fieldLabel } from "./labels";
import { blank, fixedLength, propertyNames, shapeOf, type Edit, type Schema } from "./schemaForm";

type Props = {
  schema: Schema;
  edit: Edit;
  onChange: (next: Edit) => void;
  pointer: string;
  label: string;
  marked: (pointer: string) => boolean;
};

const idOf = (pointer: string) => `cfg${pointer.replace(/[^A-Za-z0-9_]/g, "-")}`;

export function FieldEditor({ schema, edit, onChange, pointer, label, marked }: Props) {
  const id = idOf(pointer);
  const invalid = marked(pointer);
  const shape = shapeOf(schema);

  if (edit.kind === "bool") {
    return (
      <fieldset aria-invalid={invalid} data-pointer={pointer}>
        <legend>{label}</legend>
        {([true, false] as const).map((answer) => (
          <label key={String(answer)}>
            <input
              type="radio"
              name={id}
              checked={edit.value === answer}
              onChange={() => onChange({ kind: "bool", value: answer })}
            />
            {t(answer ? "cfg.yes" : "cfg.no")}
          </label>
        ))}
      </fieldset>
    );
  }

  if (edit.kind === "enum") {
    return (
      <div data-pointer={pointer}>
        <label htmlFor={id}>{label}</label>
        <select
          id={id}
          aria-invalid={invalid}
          value={edit.value ?? ""}
          onChange={(e) =>
            onChange({ kind: "enum", value: e.target.value === "" ? null : e.target.value })
          }
        >
          <option value="">{t("cfg.choose")}</option>
          {(schema.enum ?? []).map((option) => (
            <option key={String(option)} value={String(option)}>
              {String(option)}
            </option>
          ))}
        </select>
      </div>
    );
  }

  if (edit.kind === "object") {
    return (
      <fieldset aria-invalid={invalid} data-pointer={pointer}>
        <legend>{label}</legend>
        {propertyNames(schema).map((name) => (
          <FieldEditor
            key={name}
            schema={schema.properties![name]!}
            edit={edit.fields[name]!}
            onChange={(next) =>
              onChange({ kind: "object", fields: { ...edit.fields, [name]: next } })
            }
            pointer={`${pointer}/${name}`}
            label={fieldLabel(name)}
            marked={marked}
          />
        ))}
      </fieldset>
    );
  }

  if (edit.kind === "array") {
    const fixed = fixedLength(schema);
    const min = schema.minItems ?? 0;
    const replace = (i: number, next: Edit) =>
      onChange({ kind: "array", items: edit.items.map((item, j) => (j === i ? next : item)) });
    return (
      <fieldset aria-invalid={invalid} data-pointer={pointer}>
        <legend>{label}</legend>
        {edit.items.map((item, i) => (
          <div key={i}>
            <FieldEditor
              schema={schema.items!}
              edit={item}
              onChange={(next) => replace(i, next)}
              pointer={`${pointer}/${i}`}
              label={`${label} ${i + 1}`}
              marked={marked}
            />
            {fixed === null && (
              <button
                type="button"
                onClick={() =>
                  onChange({ kind: "array", items: edit.items.filter((_, j) => j !== i) })
                }
                disabled={edit.items.length <= min}
              >
                {t("cfg.removeItem")}
              </button>
            )}
          </div>
        ))}
        {fixed === null && (
          <button
            type="button"
            onClick={() =>
              onChange({ kind: "array", items: [...edit.items, blank(schema.items!)] })
            }
            disabled={schema.maxItems !== undefined && edit.items.length >= schema.maxItems}
          >
            {t("cfg.addItem")}
          </button>
        )}
      </fieldset>
    );
  }

  return (
    <div data-pointer={pointer}>
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        autoComplete="off"
        inputMode={shape === "string" ? "text" : "decimal"}
        aria-invalid={invalid}
        value={edit.raw}
        onChange={(e) => onChange({ kind: "text", raw: e.target.value })}
      />
    </div>
  );
}
