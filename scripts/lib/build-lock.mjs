/** Windows 上两种构建共用 build/backend 与 out，清理也须遵守同一个互斥锁。 */
import { createHash } from 'node:crypto'
import { once } from 'node:events'
import { realpathSync } from 'node:fs'
import { createServer } from 'node:net'

export async function acquireBuildLock(root) {
  // 构建仅支持 Windows。命名管道由系统在进程退出时释放，不留过期的锁文件。
  if (process.platform !== 'win32') return () => {}
  const key = createHash('sha256').update(realpathSync.native(root).toLowerCase()).digest('hex')
  const server = createServer(socket => socket.destroy())
  try {
    server.listen('\\\\.\\pipe\\zebovision-build-' + key)
    await once(server, 'listening')
  } catch (error) {
    if (error.code !== 'EADDRINUSE' && error.code !== 'EACCES') throw error
    throw new Error('无法锁定构建目录，请检查是否正在运行 build、build:plain 或 clean。', { cause: error })
  }
  return () => server.close()
}
