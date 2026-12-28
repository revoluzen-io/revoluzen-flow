import { navigateTo } from '../router';

/** Open one of the server's documents in Help > Documentation. `path` is a path
 *  of the document list in the backend (api/reports.py `_DOC_CATALOG`); a test
 *  checks every path used in the app against that list. */
export function openHelpDoc(path: string): void {
  try {
    sessionStorage.setItem('revoluzen_flow_help_initial_tab', 'reference');
    sessionStorage.setItem('revoluzen_flow_docs_jump_to', path);
  } catch {
    // Without session storage Help still opens, on its first page.
  }
  navigateTo('help');
}
