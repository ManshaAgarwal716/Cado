import type { AgentTask, LocalLocation, ProjectDelivery } from './api'

export function personalLocation(goal: string): LocalLocation | undefined {
  const matches = (['desktop', 'downloads', 'documents', 'pictures'] as const).filter(location =>
    new RegExp(`\\b(?:my |~/)?${location}\\b`, 'i').test(goal))
  return matches.length === 1 ? matches[0] : matches.length === 0 && photoBoothSource(goal) ? 'pictures' : undefined
}

export function photoBoothSource(goal: string): LocalLocation | undefined {
  return /\bphoto\s?booth\b/i.test(goal) && /\b(?:photos?|pictures?|images?|videos?|files?)\b/i.test(goal) ? 'pictures' : undefined
}

export function needsPersonalFolder(goal: string): boolean {
  return /\b(?:create|make|organize|organise|arrange|sort|move|copy|export|download|rename|list|inspect|put|gather|collect|group)\b/i.test(goal)
    && /\b(?:folder|folders|files|screenshots|ss|photos|pictures|downloads)\b/i.test(goal)
}

export function personalDelivery(goal: string): ProjectDelivery {
  return /\b(list|show|inspect|find|check|count|identify)\b/i.test(goal)
    && !/\b(create|write|move|copy|export|download|sort|organize|organise|save|edit|modify|rename|put)\b/i.test(goal)
    ? 'inspection' : 'changes'
}

export function goalKind(goal: string): AgentTask['kind'] {
  // Intent words in filenames or URLs are not instructions. Keep the original
  // goal for execution; remove references only when classifying its action.
  const intent = goal.replace(/https?:\/\/[^\s<>]+/gi, ' ')
    .replace(/(?:^|\s)(?:[^\s]+\/)+[^\s]+/g, ' ')
    .replace(/\b[\w.-]+\.(?:md|txt|pdf|json|py|ts|tsx|js|html|csv)\b/gi, ' ')
  if (/\b(research|compare sources|find .*?(?:internships?|opportunities|sources))\b/i.test(intent)) return 'research'
  if (/\b(?:navigate to|open (?:a |the )?website|fill (?:a |the )?form|browse|visit (?:a |the )?website)\b/i.test(intent)) return 'browser'
  if (/\b(?:codebase|repository|refactor|implement .*?feature|fix .*?bug|run .*?tests|build .*?(?:app|software|project))\b/i.test(intent)) return 'coding'
  return 'general'
}
