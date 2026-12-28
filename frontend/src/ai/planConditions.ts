/** One filter condition as three choices: a column, a comparison and a value. */
export interface Condition { column: string; op: string; value: string }

export const OPS: Array<[string, string]> = [
  ['=', 'is'], ['!=', 'is not'], ['>', 'is more than'], ['>=', 'is at least'], ['<', 'is less than'], ['<=', 'is at most'],
  ['contains', 'contains'], ['IS NOT NULL', 'has a value'], ['IS NULL', 'is empty'],
];
export const needsValue = (op: string) => !op.startsWith('IS ');

const NUMERIC = /INT|DOUBLE|FLOAT|DECIMAL|NUMERIC|REAL/i;
const SIMPLE = /^\s*("(?:[^"]|"")+"|[A-Za-z_]\w*)\s*(?:(IS NOT NULL|IS NULL)|(>=|<=|<>|!=|=|>|<|ILIKE)\s*('(?:[^']|'')*'|-?\d+(?:\.\d+)?|TRUE|FALSE))\s*$/i;

/** null when the condition is more than one comparison, so it is shown as text. */
export function readCondition(sql: string): Condition | null {
  if (!sql?.trim()) return { column: '', op: '=', value: '' };
  const m = sql.match(SIMPLE);
  if (!m) return null;
  const column = m[1].startsWith('"') ? m[1].slice(1, -1).replace(/""/g, '"') : m[1];
  if (m[2]) return { column, op: m[2].toUpperCase(), value: '' };
  const text = m[4].startsWith("'") ? m[4].slice(1, -1).replace(/''/g, "'") : m[4];
  if (/ilike/i.test(m[3])) {
    return /^%[^%_]*%$/.test(text) ? { column, op: 'contains', value: text.slice(1, -1) } : null;
  }
  return { column, op: m[3] === '<>' ? '!=' : m[3], value: text };
}

const quoted = (text: string) => `'${text.replace(/'/g, "''")}'`;
export const columnSql = (name: string) => (/^[A-Za-z_]\w*$/.test(name) ? name : `"${name.replace(/"/g, '""')}"`);

/** '' until every part is there. `type` is the column's type when it is known. */
export function writeCondition({ column, op, value }: Condition, type = ''): string {
  if (!column.trim()) return '';
  const col = columnSql(column.trim());
  if (!needsValue(op)) return `${col} ${op}`;
  const v = value.trim();
  if (!v) return '';
  if (op === 'contains') return `${col} ILIKE ${quoted(`%${v}%`)}`;
  const number = /^-?\d+(\.\d+)?$/.test(v) && (type ? NUMERIC.test(type) : true);
  const bool = /^(true|false)$/i.test(v) && (!type || /BOOL/i.test(type));
  return `${col} ${op} ${number ? v : bool ? v.toUpperCase() : quoted(v)}`;
}

export const shouldQuote = {
  /** The column of a one-comparison condition; none for anything longer. */
  columnOf(sql: string): string[] {
    const c = readCondition(sql);
    return c?.column ? [c.column] : [];
  },
};
