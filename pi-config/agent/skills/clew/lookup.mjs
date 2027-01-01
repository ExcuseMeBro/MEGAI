import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { join } from 'node:path'

const app = 'Clew.app/Contents/MacOS/clew-server'

export async function lookup(tool, value) {
  if (!['outline', 'search'].includes(tool) || typeof value !== 'string' || !value.trim())
    throw new Error('Expected outline + file or search + literal text')

  const home = process.env.HOME
  const binaries = ['/Applications/' + app, join(home, 'Applications', app)]
  for (const binary of binaries) {
    try {
      return await request(binary, home, tool, value)
    } catch (error) {
      if (error.code !== 'ENOENT') throw error
    }
  }
  throw new Error('Clew not installed; use tgrep and read')
}

function request(binary, home, tool, value) {
  return new Promise((resolve, reject) => {
    const child = spawn(binary, ['mcp', '--root', process.cwd()], {
      cwd: home, env: { HOME: home, PATH: '/usr/bin:/bin' }, stdio: ['pipe', 'pipe', 'ignore']
    })
    const timer = setTimeout(() => finish(new Error('Clew timed out')), 30000)
    const lines = createInterface({ input: child.stdout })
    let done = false
    function finish(error, result) {
      if (done) return
      done = true
      clearTimeout(timer)
      lines.close()
      child.stdin.end()
      child.kill()
      if (error) reject(error)
      else resolve(result)
    }
    child.once('error', finish)
    child.stdin.on('error', finish)
    child.once('close', () => finish(new Error('Clew closed before answering')))
    function send(method, params, id) {
      child.stdin.write(JSON.stringify({ jsonrpc: '2.0', method, params, id }) + '\n')
    }
    lines.on('line', line => {
      try {
        const { id, result, error } = JSON.parse(line)
        if (error) return finish(new Error(error.message))
        if (id === 1) {
          send('notifications/initialized', {})
          const args = tool === 'outline' ? { file: value } : { query: value, regex: false }
          send('tools/call', { name: tool, arguments: args }, 2)
        } else if (id === 2) {
          const text = result.content.map(item => item.text).join('\n')
          if (result.isError || !text.trim()) return finish(new Error(text || 'No Clew results'))
          finish(null, text.length > 8000 ? text.slice(0, 8000) + '\n[clipped]' : text)
        }
      } catch (error) { finish(error) }
    })
    send('initialize', {
      protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'megai', version: '1' }
    }, 1)
  })
}
