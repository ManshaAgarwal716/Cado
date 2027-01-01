export type MacApp = 'finder' | 'textedit' | 'notes' | 'preview' | 'safari' | 'chrome' | 'vscode' | 'terminal' | 'photobooth' | 'photos'
export type MacIntent = { goal: string; app?: MacApp; action?: 'open' | 'focus' | 'inspect' | 'shortcut' | 'type_text' | 'click_button'; arguments?: Record<string, string> }

const applications: [MacApp, RegExp][] = [
  ['finder', /\bfinder\b/i], ['textedit', /\btext\s?edit\b/i], ['notes', /\b(?:apple notes|notes app|(?:in|into|open|launch|focus|switch to|use) notes)\b/i],
  ['preview', /\bpreview\b/i], ['safari', /\bsafari\b/i], ['chrome', /\b(?:google )?chrome\b/i],
  ['vscode', /\b(?:vs\s?code|visual studio code)\b/i], ['terminal', /\bterminal\b/i], ['photobooth', /\bphoto\s?booth\b/i], ['photos', /\b(?:apple photos|photos app|open photos|launch photos|in photos)\b/i],
]
const keyNames: Record<string, string> = {
  c:'copy', v:'paste', x:'cut', a:'select_all', z:'undo', 'shift z':'redo', f:'find', n:'new_window',
  t:'new_tab', s:'save', w:'close_window', q:'quit', b:'bold', i:'italic', u:'underline', o:'open_dialog', m:'minimize', h:'hide', 'shift n':'new_folder', 'shift option v':'paste_plain',
}

export function detectMacGoal(goal: string): MacIntent | null {
  const text = goal.trim()
  if (/^(?:how|what|why|explain|research|tell me about)\b/i.test(text)) return null
  const matchedApps = applications.filter(([, pattern]) => pattern.test(text))
  const app = matchedApps.length === 1 ? matchedApps[0][0] : undefined
  const normalized = text.toLowerCase().replace(/⌘/g, ' command ').replace(/\bcmd\b/g, 'command').replace(/\+/g, ' ').replace(/\s+/g, ' ')
  const chord = normalized.match(/\bcommand\s+(?:(shift(?: option)?)\s+)?([cvxazfntswqbiuomh])\b/)
  const namedShortcut = normalized.match(/^(?:please\s+)?(?:press\s+|hit\s+|send\s+)?(escape|esc|tab|shift tab|(?:arrow )?(?:up|down|left|right)|enter|return|space|backspace|select all|undo|redo|copy|paste|cut)(?:\s+(?:in|on)\b.*|\s+(?:the )?(?:selected text|selection|clipboard)|\s*[.!]?)$/)
  let shortcut = chord ? keyNames[(chord[1] ? 'shift ' : '') + chord[2]] : undefined
  if (!shortcut && namedShortcut) shortcut = namedShortcut[1] === 'esc' ? 'escape' : namedShortcut[1].replace(/^arrow /, '').replace('return', 'enter').replaceAll(' ', '_')
  if (shortcut) return {goal:text, app, action:'shortcut', arguments:{shortcut}}
  if (app && /^(?:please\s+)?(?:open|launch|start)\b/i.test(text) && !/\b(and|then|to)\b/i.test(text)) return {goal:text, app, action:'open', arguments:{}}
  if (app && /^(?:please\s+)?(?:focus|switch to|bring .*? to (?:the )?front)\b/i.test(text)) return {goal:text, app, action:'focus', arguments:{}}
  if (app && /^(?:please\s+)?(?:inspect|check)\b/i.test(text)) return {goal:text, app, action:'inspect', arguments:{}}
  const clicking = text.match(/^(?:please\s+)?click\s+["“]([^"”]+)["”]\s+(?:in|on)\s+/i)
  if (app && clicking) return {goal:text, app, action:'click_button', arguments:{label:clicking[1]}}
  const typing = text.match(/^(?:please\s+)?type\s+["“]([^"”]+)["”]\s+(?:in|into)\s+/i)
  if (app && typing) return {goal:text, app, action:'type_text', arguments:{text:typing[1]}}
  if (app === 'photobooth' && /\b(?:folder|copy|export|download|photos)\b/i.test(text) && !/^(?:please\s+)?(?:open|launch|focus)\b/i.test(text)) return null
  if (app && /\b(?:open|launch|focus|switch|type|click|press|copy|paste|create|write|edit|control|use)\b/i.test(text)) return {goal:text, app}
  if (/\b(?:keyboard shortcut|mac control|control my mac|desktop icons|arrange .*?icons|press (?:command|cmd))\b/i.test(text)) return {goal:text}
  return null
}
