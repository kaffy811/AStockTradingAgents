import { parse as parseSfc } from '@vue/compiler-sfc'
import { parse as parseTemplate } from '@vue/compiler-dom'

// Migrate legacy copy at the presentation boundary. Expressions, request data,
// option values, event handlers and identifiers keep their original semantics.
export function localizeTemplateSource(source, id) {
  if (!id.endsWith('.vue')) return null
  const { descriptor } = parseSfc(source)
  if (!descriptor.template) return null
  const template = descriptor.template
  const edits = []
  const base = template.loc.start.offset
  const replace = (loc, value) => edits.push([base + loc.start.offset, base + loc.end.offset, value])
  const attributeExpression = (value) => value.replace(/&/g, '&amp;').replace(/"/g, '&quot;')
  const textProps = new Set(['title', 'placeholder', 'aria-label', 'alt', 'label', 'message', 'action-text'])
  function visit(node) {
    if (node.type === 2 && /[\u3400-\u9fff]/u.test(node.content)) {
      replace(node.loc, `{{ __displayText(${JSON.stringify(node.content)}) }}`)
    } else if (node.type === 5) {
      replace(node.content.loc, `__displayText(${node.content.content})`)
    } else if (node.type === 1) {
      if (node.tag === 'script' || node.tag === 'style') return
      for (const prop of node.props) {
        if (prop.type === 6 && textProps.has(prop.name) && prop.value) {
          replace(prop.loc, `:${prop.name}="__displayText(${attributeExpression(JSON.stringify(prop.value.content))})"`)
        } else if (prop.type === 7 && prop.exp) {
          if (prop.name === 'html') replace(prop.exp.loc, `__displayHtml(${prop.exp.content})`)
          if (prop.name === 'bind' && textProps.has(prop.arg?.content)) {
            replace(prop.exp.loc, `__displayText(${prop.exp.content})`)
          }
        }
      }
    }
    for (const child of node.children || []) visit(child)
  }
  visit(parseTemplate(template.content))
  if (!edits.length) return null
  const importLine = '\nimport { displayText as __displayText, displayHtml as __displayHtml } from "/src/utils/englishPresentation.js"\n'
  if (descriptor.scriptSetup) {
    const start = descriptor.scriptSetup.loc.start.offset
    edits.push([start, start, importLine])
  } else {
    edits.push([source.length, source.length, `<script setup>${importLine}</script>`])
  }
  let code = source
  for (const [start, end, value] of edits.sort((a, b) => b[0] - a[0])) {
    code = code.slice(0, start) + value + code.slice(end)
  }
  return { code, map: null }
}

export default function localizedTemplates() {
  return { name: 'tradingagents-localized-templates', enforce: 'pre', transform: localizeTemplateSource }
}
