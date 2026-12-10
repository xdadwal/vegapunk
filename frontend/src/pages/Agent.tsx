import {
  Bot,
  History,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Plus,
  RefreshCw,
  Send,
  Square,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import { followAnswer, streamChat } from './../agentStream'
import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { AgentInline } from '../components/AgentText'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ChatMessage } from '../components/ChatMessage'
import { ChatThread } from '../components/ChatThread'
import { DetailsPanel } from '../components/DetailsPanel'
import type { DetailsItem, DetailsSection } from '../components/DetailsPanel'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { PageHeader } from '../components/PageHeader'
import { ChatMessagesSkeleton, ComposerSkeleton, DetailsPanelSkeleton } from '../components/PageSkeleton'
import { Textarea } from '../components/Textarea'
import { applyEvent, finish, fromStored } from '../chatState'
import type { Msg } from '../chatState'
import { formatClock } from '../format'
import type {
  AiSettings,
  ChatDetails,
  ChatEvent,
  ContainerDetail,
  ConversationDetail,
  FindingDetail,
  Host,
} from '../types'
import { usePolling } from '../usePolling'
import { useReveal } from '../useReveal'
import { chatSections } from './chatDetails'
import './agent.css'
import './overview.css'

/** Chat details' sections while the page loads: Model, Context (its meter) and Usage. */
const PANEL_SKELETON = [
  { title: 'Model', rows: 2 },
  { title: 'Context', meter: true },
  { title: 'Usage', rows: 3 },
]

/** Questions offered while a conversation is empty, as the prototype does. */
// Suggested questions above an empty chat, one set for each thing a chat can be about. Clicking
// one sends it; the box itself starts empty in every case.
const STARTERS = [
  'Is anything wrong right now?',
  'What restarted or crashed today?',
  'What uses the most CPU and memory?',
  'How much disk space is left?',
]
// The server gives the agent the finding, container or host itself, so a question need not name it.
const FINDING_STARTERS = [
  "What's going on here, and what should I check first?",
  'What caused this?',
  'Is it still happening?',
  'How can I fix it?',
]
const CONTAINER_STARTERS = [
  "What's going on with this container, and what should I check first?",
  'Why did it restart or stop?',
  'Are there errors in its recent logs?',
  'Is its CPU and memory use normal?',
]
const HOST_STARTERS = [
  'How is this host doing, and is there anything I should look at?',
  'What uses the most CPU and memory?',
  'How much disk space is left?',
  'Is it running hot?',
]
const MAX_MESSAGE = 4_000
const PANEL_KEY = 'vegapunk.chatDetails'
const WIDE = '(min-width: 1100px)'

/** Whether the chat's details panel starts open: as it was left, else open on wide screens. */
function readPanelOpen(): boolean {
  try {
    const saved = localStorage.getItem(PANEL_KEY)
    if (saved === 'open' || saved === 'closed') return saved === 'open'
  } catch {
    // no storage: fall back to the screen's width
  }
  return typeof window.matchMedia === 'function' && window.matchMedia(WIDE).matches
}

const BUSY = 'The agent is already answering. Wait for it to finish.'
const THINKING: Msg = { role: 'assistant', text: '', steps: [], status: 'thinking' }
const STOPPED: ChatEvent = { type: 'error', code: 'stopped', message: 'Stopped.' }
const CANT_STOP = "Couldn't stop the answer. It may still finish."

type Loaded =
  | { id: string; kind: 'ok'; unavailable: boolean }
  | { id: string; kind: 'gone' }
  | { id: string; kind: 'error'; detail: string }
type Notice = { tone: 'warning' | 'danger'; text: string }
/** The details panel's first section: the chat's title, then what it is about, linked to its
 * page. Left out while there is neither (a new chat before its first answer). */
function aboutSection(about: About | null, title: string | null | undefined): DetailsSection[] {
  const items: DetailsItem[] = title ? [{ label: 'Title', value: <AgentInline text={title} /> }] : []
  if (about) items.push(aboutRow(about))
  return items.length ? [{ title: 'About', items }] : []
}

function aboutRow(about: About): DetailsItem {
  return about.kind === 'host'
    ? {
        label: 'Host',
        value: (
          <span data-testid="agent-host">
            <Link to={`/hosts/${encodeURIComponent(about.key)}`} className={about.name ? undefined : 'vp-mono'}>
              {about.name ?? about.key}
            </Link>
          </span>
        ),
      }
    : about.kind === 'container'
      ? {
          label: 'Container',
          value: (
            <span data-testid="agent-container">
              <Link to={`/containers/${encodeURIComponent(about.name)}`} className="vp-mono">
                {about.name}
              </Link>
            </span>
          ),
        }
      : {
          label: 'Finding',
          value: (
            <span data-testid="agent-finding">
              <Link to={`/findings/${encodeURIComponent(about.id)}`}>
                {about.title ? <AgentInline text={about.title} /> : 'View finding'}
              </Link>
            </span>
          ),
        }
}

/** What the conversation on screen is about: a finding (`title` is null when the server doesn't
 * know it), a container, or a host (`name` is null until the host has reported one). */
type About =
  | { kind: 'finding'; id: string; title: string | null }
  | { kind: 'container'; name: string }
  | { kind: 'host'; key: string; name: string | null }

/** What a stored conversation or a chat event says the conversation is about. */
function aboutOf(link: {
  finding_id: number | null
  finding_title?: string | null
  container_name?: string | null
  host_key?: string | null
  host_name?: string | null
}) {
  if (link.finding_id != null)
    return { kind: 'finding', id: String(link.finding_id), title: link.finding_title ?? null } satisfies About
  if (link.container_name) return { kind: 'container', name: link.container_name } satisfies About
  if (link.host_key) return { kind: 'host', key: link.host_key, name: link.host_name ?? null } satisfies About
  return null
}

/** A finding id as the chat API takes it: a positive integer, or nothing. */
function findingNumber(id: string): number | undefined {
  const n = Number(id)
  return /^[1-9][0-9]*$/.test(id) && Number.isSafeInteger(n) ? n : undefined
}

function codeOf(error: ApiError): string | undefined {
  const body = error.body
  return typeof body === 'object' && body !== null && 'code' in body
    ? String((body as { code: unknown }).code)
    : undefined
}

/** Whether `at` (a Date.now() time) was half a second ago or less. */
function justNow(at: number): boolean {
  return Date.now() - at <= 500
}

/** Whether two threads would show the same thing, so a reload that changes nothing is not applied. */
function sameThread(a: Msg[], b: Msg[]): boolean {
  const key = (list: Msg[]) =>
    JSON.stringify(
      list.map((m) => [
        m.role,
        m.text,
        m.steps.map((s) => [s.label, s.status]),
        m.status ?? null,
        m.error ?? null,
        m.stopped ?? false,
      ]),
    )
  return key(a) === key(b)
}

/** One message of the thread. An answer being written is shown at a steady pace
 * (`useReveal`), not in the bursts it arrives in. */
function PacedMessage({ m }: { m: Msg }) {
  const live = m.status === 'streaming' || m.status === 'thinking'
  const text = useReveal(m.text, live)
  return (
    <ChatMessage
      role={m.role}
      text={text}
      steps={m.steps}
      status={m.status}
      thinking={m.thinking}
      thinkingSince={m.thinkingSince}
      thoughtSeconds={m.thoughtSeconds}
    />
  )
}

export default function Agent() {
  const { request } = useAuth()
  const [params, setParams] = useSearchParams()
  const cParam = params.get('c')
  const aboutParam = params.get('about')
  const containerParam = params.get('container')
  const hostParam = params.get('host')
  const settings = usePolling<AiSettings>('/settings/ai', { intervalMs: 30_000 })

  const [messages, setMessages] = useState<Msg[]>([])
  const [draft, setDraft] = useState('')
  const [draftError, setDraftError] = useState<string | null>(null)
  const [streaming, setStreaming] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [ownId, setOwnId] = useState<string | null>(null) // a conversation this page started itself
  const [rejectedNow, setRejectedNow] = useState(false)
  const [about, setAbout] = useState<About | null>(null)
  // The finding, container or host named in the address that could not be looked up ("about:7").
  const [lookupFailed, setLookupFailed] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null) // the answer being read, sent from here or followed
  const liveId = useRef<string | null>(null) // the conversation of that answer, once known
  const stopping = useRef<AbortController | null>(null) // the read that Stop ended
  const stopAsked = useRef<AbortController | null>(null) // the read whose answer Stop is stopping
  const stopWhenKnown = useRef<AbortController | null>(null) // Stop came before the conversation's id
  const shownId = useRef<string | null>(null) // the conversation on screen
  const sentAt = useRef(0)
  const followRef = useRef<(id: string) => AbortController>(() => new AbortController())
  const requestRef = useRef(request)
  useEffect(() => {
    requestRef.current = request
  }, [request])
  useEffect(() => {
    shownId.current = ownId ?? cParam
  })

  // The chat's details panel: open by default on wide screens, and as the administrator left it.
  const [panelOpen, setPanelOpen] = useState(readPanelOpen)
  const togglePanel = (open: boolean) => {
    setPanelOpen(open)
    try {
      localStorage.setItem(PANEL_KEY, open ? 'open' : 'closed')
    } catch {
      // private browsing: the choice lasts until the page is left
    }
  }
  // Its numbers, read again after every answer.
  const [details, setDetails] = useState<{ id: string; data: ChatDetails } | null>(null)
  const detailsFor = ownId ?? cParam
  useEffect(() => {
    if (!detailsFor || streaming) return
    let ignore = false
    requestRef.current<ChatDetails>(`/agent/conversations/${encodeURIComponent(detailsFor)}/details`).then(
      (data) => {
        if (!ignore) setDetails({ id: detailsFor, data })
      },
      () => {}, // the panel is a courtesy: without its numbers the chat reads as before
    )
    return () => {
      ignore = true
    }
  }, [detailsFor, streaming, loaded])
  const shownDetails = details && details.id === detailsFor ? details.data : null

  // Load a stored conversation named in the URL, unless this page just created it. If the agent
  // is still answering in it, follow the answer.
  useEffect(() => {
    if (!cParam || cParam === ownId) return
    // An answer followed in another conversation is no longer the one on screen.
    if (liveId.current !== cParam) abort.current?.abort()
    let ignore = false
    let following: AbortController | null = null
    requestRef.current<ConversationDetail>(`/agent/conversations/${encodeURIComponent(cParam)}`).then(
      (detail) => {
        if (ignore) return
        const stored = fromStored(detail.messages)
        setMessages(detail.answering ? [...stored, THINKING] : stored)
        setAbout(aboutOf(detail))
        setLoaded({ id: cParam, kind: 'ok', unavailable: !detail.available })
        if (detail.answering) following = followRef.current(cParam)
      },
      (error: unknown) => {
        if (ignore) return
        setAbout(null)
        if (error instanceof ApiError && error.status === 404) setLoaded({ id: cParam, kind: 'gone' })
        else
          setLoaded({
            id: cParam,
            kind: 'error',
            detail: error instanceof ApiError ? error.detail : "Couldn't reach the server.",
          })
      },
    )
    return () => {
      ignore = true
      following?.abort()
    }
  }, [cParam, ownId, attempt])

  // Arriving from a finding (?about=<id>). If it already has a conversation, open that one.
  // Otherwise the next message starts one about it, and the suggestions are about it too (the
  // box stays empty). An unknown id does nothing.
  useEffect(() => {
    if (!aboutParam || cParam) return
    let ignore = false
    requestRef.current<FindingDetail>(`/findings/${encodeURIComponent(aboutParam)}`).then(
      (finding) => {
        if (ignore) return
        if (finding.conversation_id) {
          setParams({ c: finding.conversation_id }, { replace: true })
          return
        }
        setAbout({ kind: 'finding', id: String(finding.id), title: finding.title })
        setParams(
          (current) => {
            const next = new URLSearchParams(current)
            next.delete('about')
            return next
          },
          { replace: true },
        )
      },
      () => {
        // Unknown: whatever finding was shown before is not what the next message is about.
        if (ignore) return
        setAbout(null)
        setLookupFailed(`about:${aboutParam}`)
      },
    )
    return () => {
      ignore = true
    }
  }, [aboutParam, cParam, setParams])

  // Arriving from a container (?container=<name>): the same, for that container.
  useEffect(() => {
    if (!containerParam || cParam || aboutParam) return
    let ignore = false
    requestRef.current<ContainerDetail>(`/containers/${encodeURIComponent(containerParam)}`).then(
      (container) => {
        if (ignore) return
        if (container.conversation_id) {
          setParams({ c: container.conversation_id }, { replace: true })
          return
        }
        setAbout({ kind: 'container', name: container.name })
        setParams(
          (current) => {
            const next = new URLSearchParams(current)
            next.delete('container')
            return next
          },
          { replace: true },
        )
      },
      () => {
        if (ignore) return
        setAbout(null)
        setLookupFailed(`container:${containerParam}`)
      },
    )
    return () => {
      ignore = true
    }
  }, [containerParam, cParam, aboutParam, setParams])

  // Arriving from a host (?host=<key>): the same, for that host.
  useEffect(() => {
    if (!hostParam || cParam || aboutParam || containerParam) return
    let ignore = false
    requestRef.current<Host>(`/hosts/${encodeURIComponent(hostParam)}`).then(
      (host) => {
        if (ignore) return
        if (host.conversation_id) {
          setParams({ c: host.conversation_id }, { replace: true })
          return
        }
        setAbout({ kind: 'host', key: hostParam, name: host.name || host.hostname })
        setParams(
          (current) => {
            const next = new URLSearchParams(current)
            next.delete('host')
            return next
          },
          { replace: true },
        )
      },
      () => {
        if (ignore) return
        setAbout(null)
        setLookupFailed(`host:${hostParam}`)
      },
    )
    return () => {
      ignore = true
    }
  }, [hostParam, cParam, aboutParam, containerParam, setParams])

  // The address lost its conversation (the Agent link in the side nav, or New conversation):
  // show an empty thread, so what is on screen is what the next message goes to.
  const [seenParam, setSeenParam] = useState(cParam)
  if (seenParam !== cParam) {
    setSeenParam(cParam)
    if (cParam === null) {
      setMessages([])
      setLoaded(null)
      setOwnId(null)
      setAbout(null)
      setNotice(null)
      setDraftError(null)
    }
  }
  useEffect(() => {
    if (cParam === null) abort.current?.abort()
  }, [cParam])

  // Leaving the page stops reading the answer. The answer itself goes on on the server, and
  // coming back follows it again; only Stop ends it.
  useEffect(() => () => abort.current?.abort(), [])

  const loadingHistory = cParam !== null && cParam !== ownId && loaded?.id !== cParam
  const here = loaded && loaded.id === cParam ? loaded : null
  const aiOff = settings.data !== undefined && (!settings.data.configured || settings.data.active === false)
  const switchedOff = settings.data?.configured === true && settings.data.active === false
  const rejectedAt = settings.data?.key_rejected_at ?? null
  const rejected = rejectedNow || rejectedAt !== null
  // A finding, container or host named in the address that is still being looked up: sending now
  // would start a general chat instead of the one about it.
  const asked = aboutParam
    ? `about:${aboutParam}`
    : containerParam
      ? `container:${containerParam}`
      : hostParam
        ? `host:${hostParam}`
        : null
  const lookingUp = about === null && cParam === null && asked !== null && asked !== lookupFailed
  const blocked =
    !settings.data ||
    aiOff ||
    rejected ||
    loadingHistory ||
    lookingUp ||
    here?.kind === 'gone' ||
    here?.kind === 'error'

  // An answer being written keeps going in its own conversation; this only stops reading it.
  function newConversation() {
    abort.current?.abort()
    setMessages([])
    setLoaded(null)
    setOwnId(null)
    setAbout(null)
    setNotice(null)
    setDraftError(null)
    setParams({}, { replace: true })
  }

  async function loadDetail(id: string): Promise<ConversationDetail | null> {
    try {
      return await requestRef.current<ConversationDetail>(`/agent/conversations/${encodeURIComponent(id)}`)
    } catch {
      return null
    }
  }

  /** Show the conversation as stored, if it is still the one on screen and nothing else is
   * being read into it. */
  function showStored(id: string, detail: ConversationDetail, controller: AbortController) {
    if (shownId.current !== id || (abort.current !== null && abort.current !== controller)) return
    const stored = fromStored(detail.messages)
    setMessages((current) => (sameThread(current, stored) ? current : stored))
  }

  function watch(event: ChatEvent) {
    if (event.type === 'error' && event.code === 'key_rejected') {
      setRejectedNow(true)
      void settings.reload()
    }
    const at = Date.now()
    setMessages((current) => applyEvent(current, event, at))
  }

  /** A read has ended, however it ended. One that Stop ended says Stopped. */
  function settle(controller: AbortController) {
    const stopped = stopping.current === controller
    setMessages((current) => finish(stopped ? applyEvent(current, STOPPED) : current))
  }

  function release(controller: AbortController) {
    if (abort.current !== controller) return
    abort.current = null
    setStreaming(false)
  }

  /** Follow the answer the agent is writing in a conversation whose last message on screen is
   * a waiting answer: what was written so far, then the rest. */
  function follow(id: string): AbortController {
    abort.current?.abort()
    const controller = new AbortController()
    abort.current = controller
    liveId.current = id
    setStreaming(true)
    void (async () => {
      let done = false
      try {
        await followAnswer(
          id,
          (event) => {
            if (controller.signal.aborted) return
            if (event.type === 'done') done = true
            watch(event)
          },
          controller.signal,
        )
        // Dropped (another conversation, or the page left): what is on screen is not this one's.
        if (!controller.signal.aborted || stopping.current === controller) settle(controller)
      } catch (error) {
        const failure = error instanceof ApiError ? error : new ApiError(0, "Couldn't reach the server.")
        if (failure.status === 404 && codeOf(failure) === 'idle') {
          // It finished between loading the conversation and following it.
          const detail = await loadDetail(id)
          if (detail) showStored(id, detail, controller)
          else
            setMessages((current) =>
              finish(applyEvent(current, { type: 'error', code: 'connection', message: "Couldn't load the answer." })),
            )
        } else {
          setMessages((current) =>
            finish(applyEvent(current, { type: 'error', code: 'connection', message: failure.detail })),
          )
        }
      } finally {
        release(controller)
      }
      // What was followed may have missed steps: show the answer as stored.
      if (done && !controller.signal.aborted) {
        const detail = await loadDetail(id)
        if (detail && !detail.answering) showStored(id, detail, controller)
      }
    })()
    return controller
  }
  useEffect(() => {
    followRef.current = follow
  })

  /** Asking about a finding or a container can carry on the conversation it already has: show what was said
   * in it before this exchange (the thread from `offset` on). */
  async function showEarlier(id: string, offset: number) {
    const detail = await loadDetail(id)
    if (!detail || shownId.current !== id) return
    const stored = fromStored(detail.messages)
    // The server has this exchange too: its question while answering, or question and answer.
    const mine = detail.answering ? 1 : stored.at(-1)?.role === 'assistant' ? 2 : 1
    const earlier = stored.slice(0, Math.max(0, stored.length - mine))
    if (earlier.length > 0) setMessages((current) => [...earlier, ...current.slice(offset)])
  }

  function stop() {
    // Send turns into Stop in the same place, so a double-click on Send must not stop it.
    if (justNow(sentAt.current)) return
    const controller = abort.current
    if (!controller || stopAsked.current === controller || stopWhenKnown.current === controller) return
    const id = liveId.current
    // A new conversation's id comes with its first event: stop it then, and keep reading meanwhile.
    if (!id) stopWhenKnown.current = controller
    else void stopOnServer(id, controller)
  }

  /** Ask the server to stop the answer, then stop reading it. If the server can't, keep
   * reading: the answer may still finish. */
  async function stopOnServer(id: string, controller: AbortController) {
    stopAsked.current = controller
    try {
      await requestRef.current(`/agent/conversations/${encodeURIComponent(id)}/stop`, { method: 'POST' })
      if (abort.current === controller) {
        stopping.current = controller
        controller.abort()
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 404 && codeOf(error) === 'idle') {
        // It had already finished: show the answer as stored.
        if (abort.current === controller) controller.abort()
        const detail = await loadDetail(id)
        if (detail && !detail.answering) showStored(id, detail, controller)
      } else {
        setNotice({ tone: 'warning', text: CANT_STOP })
      }
    } finally {
      if (stopAsked.current === controller) stopAsked.current = null
    }
  }

  async function send(raw: string) {
    const text = raw.trim()
    if (!text || streaming || blocked) return
    if ([...text].length > MAX_MESSAGE) {
      setDraftError('Messages can be up to 4,000 characters.')
      return
    }
    setDraftError(null)
    setNotice(null)
    const before = messages
    const conversationId = ownId ?? cParam
    const findingId = !conversationId && about?.kind === 'finding' ? findingNumber(about.id) : undefined
    const container = !conversationId && about?.kind === 'container' ? about.name : undefined
    const hostKey = !conversationId && about?.kind === 'host' ? about.key : undefined
    setMessages([...before, { role: 'user', text, steps: [] }, THINKING])
    setDraft('')
    setStreaming(true)
    const controller = new AbortController()
    abort.current = controller
    liveId.current = conversationId
    sentAt.current = Date.now()
    let started = false
    let attach: string | null = null
    try {
      await streamChat(
        {
          message: text,
          conversation_id: conversationId,
          ...(findingId !== undefined && { finding_id: findingId }),
          ...(container !== undefined && { container }),
          ...(hostKey !== undefined && { host: hostKey }),
        },
        (event) => {
          started = true
          if (event.type === 'conversation') {
            liveId.current = event.id
            shownId.current = event.id // before the next render: showEarlier may answer first
            if (stopWhenKnown.current === controller) void stopOnServer(event.id, controller)
            setOwnId(event.id)
            setParams({ c: event.id }, { replace: true })
            const linked = aboutOf(event)
            // Keep a finding's title, which the event does not carry.
            setAbout((current) =>
              linked?.kind === 'finding' && current?.kind === 'finding' && current.id === linked.id ? current : linked,
            )
            if (conversationId === null && linked) void showEarlier(event.id, before.length)
          }
          watch(event)
        },
        controller.signal,
      )
      settle(controller)
    } catch (error) {
      const failure = error instanceof ApiError ? error : new ApiError(0, "Couldn't reach the server.")
      if (started) {
        // The connection broke part-way: keep what arrived and say so under it.
        setMessages((current) =>
          finish(applyEvent(current, { type: 'error', code: 'connection', message: failure.detail })),
        )
      } else {
        // Refused before any answer: take the message back out of the thread.
        setMessages(before)
        setDraft(text)
        const code = codeOf(failure)
        if (failure.status === 409 && code === 'busy') {
          if (conversationId) attach = conversationId
          else setNotice({ tone: 'warning', text: BUSY })
        } else if (failure.status === 409 && code === 'ai_off') {
          void settings.reload()
        } else if (failure.status === 404 && conversationId) {
          setLoaded({ id: conversationId, kind: 'gone' })
        } else {
          setNotice({ tone: 'danger', text: failure.detail })
        }
      }
    } finally {
      release(controller)
    }

    // Busy in this very conversation (an answer asked for in another tab, say): follow that one.
    if (attach) {
      const detail = await loadDetail(attach)
      if (detail?.answering && shownId.current === attach && abort.current === null) {
        setMessages([...fromStored(detail.messages), THINKING])
        follow(attach)
      } else {
        setNotice({ tone: 'warning', text: BUSY })
      }
    }
  }

  const header = (
    <PageHeader
      title="Agent"
      description="Chat about this host's containers, logs and metrics · read-only: changes only through fixes you approve"
      actions={
        <div className="agent-actions">
          <Link className="vp-btn vp-btn-quiet" to="/agent/history">
            <Icon icon={History} />
            History
          </Link>
          <Button onClick={newConversation}>
            <Icon icon={Plus} />
            New chat
          </Button>
        </div>
      }
    />
  )

  // The page as it will be: the thread with its message box, and Chat details beside it (open
  // or closed as it was left). Message shapes only when a chat is being opened.
  if (settings.loading) {
    return (
      <div className="page-stack agent-page">
        {header}
        <div className="agent-body" aria-busy="true">
          <span className="vp-sr-only">Loading the agent</span>
          <div className="agent-thread" aria-hidden="true">
            <div className="vp-chat">
              <div className="vp-chat-log">{cParam !== null && <ChatMessagesSkeleton />}</div>
              <div className="vp-chat-composer">
                <div className="agent-composer">
                  <ComposerSkeleton />
                  <p className="agent-disclaimer">Vegapunk is powered by an LLM and can make mistakes.</p>
                </div>
              </div>
            </div>
          </div>
          <div className="agent-side" aria-hidden="true">
            <div className="vp-btn vp-btn-ghost agent-panel-toggle" />
            <div className={panelOpen ? 'agent-panel-slot agent-panel-open' : 'agent-panel-slot'}>
              <div className="agent-panel-inner">
                <DetailsPanelSkeleton className="agent-panel" title="Chat details" sections={PANEL_SKELETON} />
              </div>
            </div>
          </div>
        </div>
      </div>
    )
  }

  if (aiOff) {
    return (
      <div className="page-stack">
        {header}
        <EmptyState
          icon={Bot}
          title={switchedOff ? 'The agent is switched off' : 'No AI provider connected'}
          action={
            <Link className="vp-btn vp-btn-primary" to="/settings">
              Open Settings
            </Link>
          }
        >
          {switchedOff
            ? 'Turn on “Enabled” in Settings to chat with the agent. Monitoring keeps working without it.'
            : 'Connect an AI provider to chat with the agent. Monitoring keeps working without it.'}
        </EmptyState>
      </div>
    )
  }

  // Suggestions for what the chat is about: none while a finding, container or host named in the
  // address is still being looked up, so the general ones never flash first.
  const suggested =
    about?.kind === 'finding'
      ? FINDING_STARTERS
      : about?.kind === 'container'
        ? CONTAINER_STARTERS
        : about?.kind === 'host'
          ? HOST_STARTERS
          : STARTERS
  const starters = !lookingUp && messages.length === 0 && !loadingHistory && !streaming && !blocked
  const composer = (
    <div className="agent-composer">
      {starters && (
        <div className="agent-starters" role="group" aria-labelledby="agent-starters-label">
          <span id="agent-starters-label" className="agent-starters-label">
            Suggested
          </span>
          {suggested.map((q) => (
            <Button key={q} size="sm" variant="ghost" onClick={() => void send(q)}>
              {q}
            </Button>
          ))}
        </div>
      )}
      <div className="vp-composer">
        <Textarea
          label="Message the agent"
          labelHidden
          rows={1}
          submitOnEnter
          value={draft}
          // A draft can be written while the subject loads; only sending waits.
          disabled={blocked && !lookingUp}
          error={draftError ?? undefined}
          onChange={(e) => {
            setDraft(e.target.value)
            setDraftError(null)
          }}
          onSubmit={(text) => void send(text)}
        />
        {streaming ? (
          <Button className="btn-icon" aria-label="Stop" title="Stop" onClick={() => stop()}>
            <Icon icon={Square} />
          </Button>
        ) : (
          <Button
            variant="primary"
            className="btn-icon"
            aria-label="Send"
            title="Send"
            disabled={blocked}
            onClick={() => void send(draft)}
          >
            <Icon icon={Send} />
          </Button>
        )}
      </div>
      <p className="agent-disclaimer">Vegapunk is powered by an LLM and can make mistakes.</p>
    </div>
  )

  return (
    <div className="page-stack agent-page">
      {header}
      {rejected && (
        <Alert tone="danger" title="Your AI provider rejected the API key">
          Chat is paused{rejectedAt ? ` since ${formatClock(rejectedAt)}` : ''}. Save a working key in{' '}
          <Link to="/settings">Settings</Link>.
        </Alert>
      )}
      {notice && <Alert tone={notice.tone} title={notice.text} />}
      {here?.kind === 'gone' && <Alert tone="warning" title="That chat no longer exists." />}
      {here?.kind === 'ok' && here.unavailable && (
        <Alert tone="info" title="This chat is no longer available. Start a new one." />
      )}
      {here?.kind === 'error' && (
        <EmptyState
          kind="error"
          title="Couldn't load this chat"
          action={
            <Button onClick={() => setAttempt((n) => n + 1)}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {here.detail} The chat is still saved.
        </EmptyState>
      )}

      <div className="agent-body">
        <div className="agent-thread">
          <ChatThread composer={composer} followKey={messages.filter((m) => m.role === 'user').length}>
            {loadingHistory ? (
              <div className="agent-history-loading" aria-busy="true">
                <span className="vp-sr-only">Loading the chat</span>
                <ChatMessagesSkeleton />
              </div>
            ) : messages.length === 0 ? (
              <EmptyState title="Start a chat" icon={Bot} compact>
                Pick a question below, or write your own.
              </EmptyState>
            ) : (
              messages.map((m, i) => (
                <div key={i}>
                  <PacedMessage m={m} />
                  {m.error && <Alert tone="danger" title={m.error} />}
                  {m.stopped && <p className="page-note agent-stopped">Stopped.</p>}
                </div>
              ))
            )}
          </ChatThread>
        </div>
        {/* The panel and its toggle, a strip on the panel's left edge (its chevron at the middle)
         * that slides with it. The
         * panel stays in the page so it can slide; while closed it is hidden from everyone. */}
        <div className="agent-side">
          <button
            type="button"
            className="vp-btn vp-btn-ghost agent-panel-toggle"
            aria-label={panelOpen ? 'Hide chat details' : 'Show chat details'}
            title={panelOpen ? 'Hide chat details' : 'Show chat details'}
            aria-expanded={panelOpen}
            aria-controls="agent-panel"
            onClick={() => togglePanel(!panelOpen)}
          >
            <Icon icon={panelOpen ? ChevronRight : ChevronLeft} strokeWidth={1.25} className="toggle-wide" />
            <Icon icon={panelOpen ? ChevronUp : ChevronDown} strokeWidth={1.25} className="toggle-narrow" />
          </button>
          <div
            id="agent-panel"
            className={panelOpen ? 'agent-panel-slot agent-panel-open' : 'agent-panel-slot'}
            aria-hidden={!panelOpen}
            inert={!panelOpen}
          >
            <div className="agent-panel-inner">
              <DetailsPanel
                className="agent-panel"
                title="Chat details"
                sections={[
                  ...aboutSection(about, shownDetails?.title),
                  ...chatSections(shownDetails, {
                    model: settings.data?.model,
                    thinking: settings.data?.thinking,
                    effort: settings.data?.effort,
                  }),
                ]}
                footer={shownDetails ? `Answers from the last ${shownDetails.keep_days} days.` : undefined}
              />
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
