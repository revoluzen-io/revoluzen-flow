/**
 * The Guided Builder asks in plain words ("Metrics: sum(amount)"). Steps read
 * their settings under their own names and shapes, so this turns one into the
 * other. Without it the settings were saved where no step looks.
 */

const list = (text: unknown): string[] =>
  String(text ?? '').split(',').map((s) => s.trim()).filter(Boolean);

/** Split on commas that are not inside brackets or quotes. */
function items(text: unknown): string[] {
  const out: string[] = [];
  let depth = 0;
  let quote = '';
  let part = '';
  for (const ch of String(text ?? '')) {
    if (quote) { if (ch === quote) quote = ''; }
    else if (ch === "'" || ch === '"') quote = ch;
    else if (ch === '(') depth++;
    else if (ch === ')') depth--;
    if (ch === ',' && depth === 0 && !quote) { out.push(part); part = ''; } else part += ch;
  }
  return [...out, part].map((s) => s.trim()).filter(Boolean);
}

const FUNCTIONS: Record<string, string> = {
  sum: 'SUM', total: 'SUM', avg: 'AVG', average: 'AVG', count: 'COUNT', min: 'MIN', max: 'MAX',
};

function metrics(text: unknown) {
  return items(text).flatMap((item) => {
    const m = item.match(/^(\w+)\s*(?:\(\s*([\w*]*)\s*\)|\s+(?:of\s+)?(\w+))?(?:\s+as\s+(\w+))?$/i);
    const fn = m && FUNCTIONS[m[1].toLowerCase()];
    if (!m || !fn) return [];
    const column = m[2] || m[3] || '*';
    if (column === '*' && fn !== 'COUNT') return [];
    return [{ column, function: fn, alias: m[4] || (column === '*' ? 'count' : `${fn.toLowerCase()}_${column}`) }];
  });
}

/** "a=b", split at the first single "=". */
function pairs(text: unknown): Array<[string, string]> {
  return items(text).flatMap((item): Array<[string, string]> => {
    const m = item.match(/^([^=<>!]+?)\s*(?:=(?!=)|->|→|\bto\b)\s*(.+)$/);
    return m ? [[m[1].trim(), m[2].trim()]] : [];
  });
}

/** What the person typed on a card → the settings the step reads. */
export function guidedParams(type: string, typed: Record<string, any>): Record<string, any> {
  switch (type) {
    case 'sort': {
      const down = /^desc/i.test(String(typed.order || '').trim());
      return { sort_by: list(typed.columns).map((c) => (down && !/\s(asc|desc)$/i.test(c) ? `${c} DESC` : c)) };
    }
    case 'deduplicate':
      return { key: list(typed.key), strategy: 'keep_first' };
    case 'aggregate':
      return { group_by: list(typed.group_by), functions: metrics(typed.metrics) };
    case 'transform':
      return { expression: String(typed.sql || '').trim() };
    case 'validate':
      return { rules: items(typed.rules).map((condition) => ({ name: condition, condition })) };
    case 'rename':
      return { mappings: Object.fromEntries(pairs(typed.mappings)), keep_unmapped: true };
    case 'derived_column':
      return { columns: pairs(typed.expression).map(([name, expression]) => ({ name, expression })) };
    case 'conditional_split':
      return { conditions: typed.condition ? [{ name: 'match', condition: String(typed.condition).trim() }] : [], default_output: 'default' };
    case 'db_source':
    case 'db_sink': {
      const name = String(typed.table_name || '').trim();
      const dot = name.indexOf('.');
      return dot > 0 ? { schema: name.slice(0, dot), table: name.slice(dot + 1) } : { table: name };
    }
    default:
      return { ...typed };
  }
}

const BARE = /^(?:guided(?:\s+builder)?|wizard|step\s+by\s+step|guide\s+me\b.*|help\s+me\s+build|(?:(?:please|can\s+you|could\s+you|help\s+me|i\s+want\s+to|i\s+need\s+to|i'?d\s+like\s+to|let'?s)\s+)*(?:build|create|make|start|set\s?up|new)(?:\s+(?:me|a|an|the|my|new|first))*\s+(?:data\s+)?pipeline(?:\s+(?:please|for\s+me))?)[\s.!?]*$/i;

/** "Build a pipeline", with nothing about what it should do. */
export function wantsGuidedBuilder(text: string): boolean {
  return BARE.test(text.trim());
}
