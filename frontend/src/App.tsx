import { useCallback, useEffect, useRef, useState } from 'react'
import { BrowserRouter, Link, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { Copy, Gamepad2, LogOut, Plus, Search, Users, Wifi, WifiOff } from 'lucide-react'

const API = (
  import.meta.env.VITE_API_URL ||
  (import.meta.env.PROD ? 'https://gametime-r4hq.onrender.com/api' : '/api')
).replace(/\/+$/, '')

type Session = { token: string; player: { id: string; name: string } }
type WinningLine = { line_type: 'row' | 'column' | 'diagonal'; line_identifier: number; numbers: number[] }
type PlayerProgress = { id: string; lineCount: number; points: number; lines: Array<{ line_type: string; line_identifier: number }> }
type NumberAnnouncement = {
  type: 'number_announced'
  roundId: string
  number: number
  history: number[]
  players: PlayerProgress[]
  roundStatus: string
  activePlayerId: string | null
  activePlayerName: string | null
  turnPosition: number | null
  winnerId?: string
  winnerName?: string
  winnerLineCount?: number
  winnerPoints?: number
  winningLine?: WinningLine
}
type TurnUpdate = {
  type: 'countdown_completed' | 'turn_changed' | 'waiting_for_players'
  roundId: string
  roundStatus: string
  activePlayerId: string | null
  activePlayerName: string | null
  turnPosition: number | null
}
type RoomState = {
  room: { name: string; key: string; game: string; status: string; maxPlayers: number; hostId: string }
  players: Array<{ id: string; name: string; host: boolean; connected: boolean }>
  round?: {
    id: string
    number: number
    status: string
    winnerId?: string
    winnerName?: string
    winnerLineCount?: number
    winnerPoints?: number
    winningLine?: WinningLine | null
    currentNumber?: number
    history: number[]
    activePlayerId?: string | null
    activePlayerName?: string | null
    turnPosition?: number | null
    countdownEndsAt?: number | null
    serverNow?: number | null
  }
  self?: { id: string; card: (number|string)[][]; selections: number[]; lines: Array<{ line_type: string; line_identifier: number }>; lineCount: number; points: number }
  standings?: Array<{ id: string; name: string; lineCount: number; points: number }>
}

function applyNumberAnnouncement(state: RoomState | null, event: NumberAnnouncement): RoomState | null {
  if (!state?.round || state.round.id !== event.roundId || event.history.length < state.round.history.length) {
    return state
  }
  const currentPlayerProgress = event.players.find(player => player.id === state.self?.id)
  return {
    ...state,
    room: { ...state.room, status: event.winnerId ? 'ended' : state.room.status },
    round: {
      ...state.round,
      status: event.roundStatus,
      currentNumber: event.number,
      history: event.history,
      activePlayerId: event.activePlayerId,
      activePlayerName: event.activePlayerName,
      turnPosition: event.turnPosition,
      winnerId: event.winnerId ?? state.round.winnerId,
      winnerName: event.winnerName ?? state.round.winnerName,
      winnerLineCount: event.winnerLineCount ?? state.round.winnerLineCount,
      winnerPoints: event.winnerPoints ?? state.round.winnerPoints,
      winningLine: event.winningLine ?? state.round.winningLine,
    },
    self: state.self ? {
      ...state.self,
      selections: [...new Set([...state.self.selections, ...event.history])],
      lines: currentPlayerProgress?.lines ?? state.self.lines,
      lineCount: currentPlayerProgress?.lineCount ?? state.self.lineCount,
      points: currentPlayerProgress?.points ?? state.self.points,
    } : state.self,
    standings: state.standings?.map(standing => {
      const progress = event.players.find(player => player.id === standing.id)
      return progress
        ? { ...standing, lineCount: progress.lineCount, points: progress.points }
        : standing
    }),
  }
}

function applyTurnUpdate(state: RoomState | null, event: TurnUpdate): RoomState | null {
  if (!state?.round || state.round.id !== event.roundId) return state
  return {
    ...state,
    round: {
      ...state.round,
      status: event.roundStatus,
      activePlayerId: event.activePlayerId,
      activePlayerName: event.activePlayerName,
      turnPosition: event.turnPosition,
    },
  }
}

function keepLatestSnapshot(current: RoomState | null, next: RoomState): RoomState {
  const statusOrder: Record<string, number> = {countdown: 0, active: 1, ended: 2}
  if (
    current?.round
    && next.round
    && current.round.id === next.round.id
    && (
      current.round.history.length > next.round.history.length
      || (statusOrder[current.round.status] || 0) > (statusOrder[next.round.status] || 0)
    )
  ) {
    return current
  }
  return next
}

function getSession(): Session | null {
  const value = localStorage.getItem('fun-games-session')
  return value ? JSON.parse(value) : null
}

async function api(path: string, session: Session, method = 'GET', body?: object) {
  const response = await fetch(`${API}${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-Player-Token': session.token },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await parseApiResponse(response)
  return data
}

async function parseApiResponse(response: Response) {
  const text = await response.text()
  let data
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    const detail = text.trim()
    if (response.status === 404 && !response.headers.get('content-type')?.includes('application/json')) {
      throw new Error('API route not found. Set VITE_API_URL to the Django backend URL ending in /api.')
    }
    throw new Error(response.ok
      ? `The server returned an invalid response (HTTP ${response.status}).`
      : `Request failed (HTTP ${response.status})${detail ? `: ${detail.slice(0, 160)}` : ''}`)
  }
  if (!response.ok) throw new Error(data?.error || `Request failed (HTTP ${response.status})`)
  if (data === null) throw new Error(`The server returned an empty response (HTTP ${response.status}).`)
  return data
}

function Header({ sessionName }: { sessionName?: string }) {
  return (
    <header className="header">
      <Link to="/" className="brand"><span className="brand-mark"><Gamepad2 size={22}/></span> FUN GAMES</Link>
      <nav>
        <a href="#games">Available Games</a>
        <a href="#how">How to Play</a>
      </nav>
      {sessionName && <div className="player-chip"><span className="status-dot"/> {sessionName}</div>}
    </header>
  )
}

function Home() {
  const navigate = useNavigate()
  const [session, setSession] = useState<Session | null>(getSession())
  const [modal, setModal] = useState<'create' | 'join' | null>(null)
  const [name, setName] = useState('')
  const [roomName, setRoomName] = useState('')
  const [maxPlayers, setMaxPlayers] = useState(6)
  const [search, setSearch] = useState('')
  const [rooms, setRooms] = useState<Array<{name:string; key:string; game:string; players:number; maxPlayers:number}>>([])
  const [error, setError] = useState('')

  useEffect(() => {
    if (!session) {
      const guestName = `Guest${Math.floor(1000 + Math.random()*9000)}`
      fetch(`${API}/players/session/`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({name:guestName}) })
        .then(parseApiResponse).then(data => { localStorage.setItem('fun-games-session', JSON.stringify(data)); setSession(data); setName(data.player.name) })
        .catch(e => setError((e as Error).message))
    } else setName(session.player.name)
  }, [])

  const searchRooms = async () => {
    if (!session) return
    try { const data = await api(`/rooms/?search=${encodeURIComponent(search)}`, session); setRooms(data.rooms) }
    catch (e) { setError((e as Error).message) }
  }

  useEffect(() => { if (modal === 'join' && session) searchRooms() }, [modal])

  const createRoom = async () => {
    setError('')
    if (!session) {
      setError('Your player session is unavailable. Check the backend connection and reload the page.')
      return
    }
    try {
      const data = await api('/rooms/', session, 'POST', {name: roomName, maxPlayers, hostName:name})
      navigate(`/room/${data.room.room.key}`)
    } catch (e) { setError((e as Error).message) }
  }

  const joinKey = async (key: string) => {
    if (!session) return
    setError('')
    try { await api(`/rooms/${key}/join/`, session, 'POST', {name}); navigate(`/room/${key}`) }
    catch (e) { setError((e as Error).message) }
  }

  return (
    <div className="page">
      <Header sessionName={name}/>
      <main>
        <section className="hero-section">
          <div className="hero-copy">
            <div className="eyebrow">MULTIPLAYER PARTY GAMES</div>
            <h1>Play Together.<br/><span>Have Fun Together!</span></h1>
            <p>Create private rooms and play real-time games with friends. No accounts, just good times.</p>
            <div className="hero-actions">
              <button className="button primary" onClick={() => setModal('create')}><Plus size={18}/> Create Room</button>
              <button className="button secondary" onClick={() => setModal('join')}><Users size={18}/> Join Room</button>
            </div>
          </div>
          <div className="hero-art"><div className="ball ball-one">B</div><div className="ball ball-two">I</div><div className="ball ball-three">N</div><div className="ball ball-four">G</div><div className="ball ball-five">O</div></div>
        </section>
        <section id="games" className="games-section">
          <div className="section-heading"><div><span>GAMES</span><h2>Choose a game</h2></div></div>
          <article className="game-card">
            <div className="game-visual"><div className="mini-card">{['B','I','N','G','O'].map((letter,i)=><b key={letter} className={i===2?'free':''}>{i===2?'★':letter}</b>)}</div></div>
            <div className="game-info"><div className="live-label">MULTIPLAYER</div><h3>BINGO</h3><p>Call numbers and complete five lines before your friends.</p><button className="button primary" onClick={() => setModal('create')}>Play Now</button></div>
          </article>
        </section>
        <section id="how" className="how-section"><span>HOW TO PLAY</span><h2>Three steps. One winner.</h2><div className="steps"><div><b>1</b><h3>Create or join</h3><p>Start a private room and share the key.</p></div><div><b>2</b><h3>Call a number</h3><p>Select an uncalled number on your own board to announce it to everyone.</p></div><div><b>3</b><h3>Complete five lines</h3><p>The first player to complete five horizontal, vertical, or diagonal lines wins.</p></div></div></section>
      </main>
      {modal && <div className="modal-backdrop" onMouseDown={() => setModal(null)}><div className="modal" onMouseDown={e=>e.stopPropagation()}>
        <button className="modal-close" onClick={()=>setModal(null)}>×</button>
        {modal === 'create' ? <>
          <h2>Create a BINGO room</h2><p>Set up a private game for your friends.</p>
          <label>Player name<input value={name} onChange={e=>setName(e.target.value)} placeholder="Your name"/></label>
          <label>Room name<input value={roomName} onChange={e=>setRoomName(e.target.value)} placeholder="Friday Night Bingo"/></label>
          <label>Maximum players<select value={maxPlayers} onChange={e=>setMaxPlayers(Number(e.target.value))}>{[2,3,4,5,6,7,8,9,10].map(n=><option key={n} value={n}>{n} players</option>)}</select></label>
          {error && <div className="error">{error}</div>}<button className="button primary full" onClick={createRoom}>Create Room</button>
        </> : <>
          <h2>Join a room</h2><p>Enter a room key or choose an available room.</p>
          <label>Your name<input value={name} onChange={e=>setName(e.target.value)} placeholder="Enter your name"/></label>
          <label>Room key<div className="inline-field"><input onKeyDown={e=>{if(e.key==='Enter') joinKey((e.target as HTMLInputElement).value)}} placeholder="ABCD1234"/><button className="button primary" onClick={e=>joinKey((e.currentTarget.previousElementSibling as HTMLInputElement).value)}>Join</button></div></label>
          <div className="search-row"><Search size={17}/><input value={search} onChange={e=>setSearch(e.target.value)} onKeyUp={searchRooms} placeholder="Search room name"/></div>
          <div className="room-list">{rooms.map(r=><button key={r.key} onClick={()=>joinKey(r.key)}><div><b>{r.name}</b><span>{r.players}/{r.maxPlayers} players</span></div><code>{r.key}</code></button>)}</div>
          {error && <div className="error">{error}</div>}
        </>}
      </div></div>}
    </div>
  )
}

function RoomPage() {
  const { key } = useParams()
  const navigate = useNavigate()
  const [session, setSession] = useState<Session|null>(getSession())
  const [state, setState] = useState<RoomState|null>(null)
  const [error, setError] = useState('')
  const [connected, setConnected] = useState(false)
  const [joinPrompt, setJoinPrompt] = useState(false)
  const [joinName, setJoinName] = useState(session?.player.name || '')
  const [countdownRemaining, setCountdownRemaining] = useState<number|null>(null)
  const [callingNumber, setCallingNumber] = useState<number|null>(null)
  const [copiedKey, setCopiedKey] = useState(false)
  const [copiedInvite, setCopiedInvite] = useState(false)
  const socketRef = useRef<WebSocket|null>(null)
  const beginRequestedRoundRef = useRef<string|null>(null)
  const beginRetryAtRef = useRef(0)
  const countdownRoundIdRef = useRef<string|null>(null)

  useEffect(() => {
    if (session) return
    const guestName = `Guest${Math.floor(1000 + Math.random()*9000)}`
    fetch(`${API}/players/session/`, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:guestName}) })
      .then(parseApiResponse).then(data => {
        localStorage.setItem('fun-games-session', JSON.stringify(data))
        setSession(data)
        setJoinName(data.player.name)
      })
      .catch(e => setError((e as Error).message))
  }, [])

  useEffect(() => {
    if (!state || !session || state.room.status !== 'waiting') return
    const alreadyJoined = state.players.some(p => p.id === session.player.id)
    setJoinPrompt(!alreadyJoined)
  }, [state, session])

  const copyText = async (text: string, kind: 'key'|'invite') => {
    try { await navigator.clipboard.writeText(text) }
    catch {
      const area = document.createElement('textarea')
      area.value = text
      document.body.appendChild(area)
      area.select()
      document.execCommand('copy')
      area.remove()
    }
    if (kind === 'key') { setCopiedKey(true); window.setTimeout(() => setCopiedKey(false), 1800) }
    else { setCopiedInvite(true); window.setTimeout(() => setCopiedInvite(false), 1800) }
  }

  const refresh = async () => {
    if (!session || !key) return
    try {
      const snapshot: RoomState = await api(`/rooms/${key}/`, session)
      setState(current => keepLatestSnapshot(current, snapshot))
    } catch (e) { setError((e as Error).message) }
  }

  const beginRound = useCallback(async (roundId: string) => {
    if (!session || !key) return
    try {
      const event: TurnUpdate | { type: 'countdown_wait' } = await api(`/rooms/${key}/begin/`, session, 'POST', {roundId})
      if (event.type === 'countdown_wait') {
        beginRequestedRoundRef.current = null
        beginRetryAtRef.current = Date.now() + 150
        return
      }
      setState(current => applyTurnUpdate(current, event))
    } catch (e) {
      setError((e as Error).message)
      beginRequestedRoundRef.current = null
      beginRetryAtRef.current = Date.now() + 500
    }
  }, [key, session])

  useEffect(() => {
    const round = state?.round
    if (!session || !round || round.status !== 'countdown' || !round.countdownEndsAt) {
      countdownRoundIdRef.current = null
      setCountdownRemaining(null)
      return
    }
    const serverOffset = (round.serverNow || Date.now()) - Date.now()
    const tick = () => {
      const millisecondsLeft = round.countdownEndsAt! - (Date.now() + serverOffset)
      const secondsLeft = Math.max(0, Math.ceil(millisecondsLeft / 1000))
      const newCountdown = countdownRoundIdRef.current !== round.id
      countdownRoundIdRef.current = round.id
      setCountdownRemaining(current => newCountdown || current === null
        ? secondsLeft
        : Math.min(current, secondsLeft))
      if (
        millisecondsLeft <= 0
        && beginRequestedRoundRef.current !== round.id
        && Date.now() >= beginRetryAtRef.current
      ) {
        beginRequestedRoundRef.current = round.id
        void beginRound(round.id)
      }
    }
    tick()
    const interval = window.setInterval(tick, 100)
    return () => window.clearInterval(interval)
  }, [state?.round?.id, state?.round?.status, state?.round?.countdownEndsAt, state?.round?.serverNow, beginRound])

  useEffect(() => {
    refresh()
    const interval = window.setInterval(refresh, 10000)
    if (!session) return () => clearInterval(interval)
    let socket: WebSocket
    let reconnectTimer: number | undefined
    let disposed = false

    const connect = () => {
      if (disposed) return
      const socketUrl = new URL(API, location.origin)
      socketUrl.protocol = socketUrl.protocol === 'https:' ? 'wss:' : 'ws:'
      socketUrl.pathname = `/ws/rooms/${encodeURIComponent(key || '')}/`
      socketUrl.searchParams.set('token', session.token)
      socket = new WebSocket(socketUrl)
      socketRef.current = socket
      socket.onopen = () => setConnected(true)
      socket.onclose = () => {
        setConnected(false)
        reconnectTimer = window.setTimeout(connect, 2000)
      }
      socket.onmessage = event => {
        try {
          const message = JSON.parse(event.data)
          if (message.type === 'state_snapshot') {
            setState(current => keepLatestSnapshot(current, message.payload))
            return
          }
          if (message.event?.type === 'number_announced') {
            setState(current => applyNumberAnnouncement(current, message.event))
            setCallingNumber(current => current === message.event.number ? null : current)
            return
          }
          if (
            message.event?.type === 'countdown_updated'
            && message.event.roundId === countdownRoundIdRef.current
          ) {
            setCountdownRemaining(current => current === null
              ? message.event.secondsRemaining
              : Math.min(current, message.event.secondsRemaining))
            return
          }
          if (['countdown_completed', 'turn_changed', 'waiting_for_players'].includes(message.event?.type)) {
            setState(current => applyTurnUpdate(current, message.event))
            return
          }
          if (message.event?.type === 'countdown_started') {
            void refresh()
            return
          }
        } catch {}
        refresh()
      }
    }

    connect()
    return () => {
      disposed = true
      clearInterval(interval)
      if (reconnectTimer) window.clearTimeout(reconnectTimer)
      socket?.close()
    }
  }, [key, session?.token])

  if (!session) return <div className="loading">Starting your player session…</div>
  if (!state) return <div className="loading">{error || 'Loading room…'}</div>

  const isHost = state.room.hostId === session.player.id
  const isMyTurn = state.round?.status === 'active' && state.round.activePlayerId === session.player.id
  const countdownOverlay = state.round?.status === 'countdown' && countdownRemaining !== null
    ? <div className="countdown-overlay"><span>{countdownRemaining > 0 ? 'GET READY' : 'START'}</span><b>{countdownRemaining > 0 ? countdownRemaining : 'START'}</b></div>
    : null
  const leave = async () => { await api(`/rooms/${key}/leave/`, session, 'POST'); navigate('/') }
  const joinRoom = async () => {
    if (!joinName.trim()) { setError('Please enter your name'); return }
    try {
      const joined = await api(`/rooms/${key}/join/`, session, 'POST', {name:joinName.trim()})
      const updated = {...session, player:{...session.player, name:joinName.trim()}}
      localStorage.setItem('fun-games-session', JSON.stringify(updated))
      setSession(updated)
      setState(joined)
      setJoinPrompt(false)
    } catch(e) { setError((e as Error).message) }
  }
  const start = async () => {
    try {
      const snapshot: RoomState = await api(`/rooms/${key}/start/`, session, 'POST')
      setState(current => keepLatestSnapshot(current, snapshot))
    } catch(e) { setError((e as Error).message) }
  }
  const rematch = async () => {
    try {
      const snapshot: RoomState = await api(`/rooms/${key}/rematch/`, session, 'POST')
      setState(current => keepLatestSnapshot(current, snapshot))
    } catch(e) { setError((e as Error).message) }
  }
  const selectNumber = async (number:number) => {
    if (!state.round || state.round.status !== 'active' || !isMyTurn || callingNumber !== null) return
    setCallingNumber(number)
    try {
      const event: NumberAnnouncement = await api(`/rooms/${key}/select/`, session, 'POST', {
        roundId: state.round.id,
        number,
        expectedOrder: state.round.history.length,
      })
      setError('')
      setState(current => applyNumberAnnouncement(current, event))
    } catch(e) {
      setError((e as Error).message)
      void refresh()
    } finally {
      setCallingNumber(null)
    }
  }

  if (state.round?.status === 'ended') {
    const winner = state.round.winnerName || state.standings?.find(p=>p.id===state.round?.winnerId)?.name || 'Player'
    const line = state.round.winningLine
    const lineLabel = line
      ? line.line_type === 'row'
        ? `row ${line.line_identifier + 1}`
        : line.line_type === 'column'
          ? `column ${line.line_identifier + 1}`
          : line.line_identifier === 0 ? 'top-left diagonal' : 'top-right diagonal'
      : 'a straight line'
    const won = state.round.winnerId === session.player.id
    return <><div className="page game-page"><Header sessionName={session.player.name}/><main className="result-screen"><div className="result-card"><div className="trophy">★</div><h1>{won?'BINGO! YOU WON!':'GAME OVER!'}</h1>{!won&&<h2>{winner} WON!</h2>}<p>Winning {lineLabel}{line ? `: ${line.numbers.join(' · ')}` : ''}</p><p>{Math.min(state.round.winnerPoints || 0, 5)}/5 winning points</p><div className="result-standings">{state.standings?.map(player=><div key={player.id}><span>{player.name}</span><b>{Math.min(player.points, 5)}/5 points</b></div>)}</div><div className="result-actions"><button className="button primary" onClick={rematch} disabled={!isHost}>{isHost?'Play Again':'Waiting for host'}</button><button className="button secondary" onClick={leave}>Exit Lobby</button></div></div></main></div>{countdownOverlay}</>
  }

  if (state.room.status === 'waiting') return (
    <>
    {joinPrompt && <div className="modal-backdrop"><div className="modal join-modal"><h2>Join {state.room.name}</h2><p>Enter your name and join this BINGO room.</p><label>Your name<input value={joinName} onChange={e=>setJoinName(e.target.value)} placeholder="Player name"/></label><div className="room-key-preview"><span>ROOM KEY</span><b>{state.room.key}</b></div>{error&&<div className="error">{error}</div>}<button className="button primary full" onClick={joinRoom}>Join Room</button></div></div>}
    <div className="page lobby-page"><Header sessionName={session.player.name}/>
      <main className="lobby"><div className="lobby-main"><div className="lobby-title"><div><span>WAITING LOBBY</span><h1>{state.room.name}</h1></div><div className={connected?'connection online':'connection'}>{connected?<Wifi size={16}/>:<WifiOff size={16}/>} {connected?'Connected':'Reconnecting'}</div></div>
        <div className="room-info"><div><span>ROOM KEY</span><button onClick={()=>copyText(state.room.key,'key')}><b>{copiedKey?'COPIED!':state.room.key}</b><Copy size={16}/></button></div><div><span>GAME</span><b>BINGO</b></div><div><span>PLAYERS</span><b>{state.players.length}/{state.room.maxPlayers}</b></div></div>
        <div className="player-grid">{state.players.map(p=><div className="player-card" key={p.id}><div className="avatar">{p.name.slice(0,1).toUpperCase()}</div><div><b>{p.name}</b><span>{p.host?'HOST':'PLAYER'} · {p.connected?'Connected':'Disconnected'}</span></div></div>)}</div>
        {error&&<div className="error">{error}</div>}
        <div className="lobby-actions"><button className="button secondary" onClick={()=>copyText(`${window.location.origin}/room/${state.room.key}`,'invite')}>{copiedInvite?'Copied!':'Copy Invitation Link'}</button><button className="button danger" onClick={leave}><LogOut size={17}/> Leave Room</button>{isHost&&<button className="button primary" disabled={state.players.filter(p=>p.connected).length<2} onClick={start}>Start Game</button>}</div>
      </div></main>
    </div>
    {countdownOverlay}
    </>
  )

  const history = state.round?.history || []
  const tubeNumbers = history.slice(-10).reverse()
  const card = state.self?.card || []
  const selections = new Set(state.self?.selections || [])
  return (
    <><div className="page game-page"><Header sessionName={session.player.name}/>
      <main className="game-layout"><aside className="game-side"><div><span>ROUND STATUS</span><h2>{state.room.name}</h2></div><div className="standings"><h3>Standings</h3>{state.standings?.map(p=><div key={p.id} className={p.id===state.round?.activePlayerId?'turn-active':''}><span>{p.name}</span>{p.id===state.round?.activePlayerId&&<span className="turn-badge">{p.id===session.player.id?'YOUR TURN':'TURN'}</span>}<b>{Math.min(p.points, 5)}/5 pts</b></div>)}</div><button className="button danger" onClick={leave}><LogOut size={16}/> Leave Game</button></aside>
        <section className="game-center"><div className="announcement"><span>ANNOUNCED NUMBER</span>{callingNumber !== null&&<span className="announcement-pending">Calling {callingNumber}…</span>}
          <div className={`turn-message ${isMyTurn?'your-turn':''}`} aria-live="polite">
            {state.round?.status === 'countdown'
              ? 'Get ready for the first turn'
              : state.round?.activePlayerName
                ? isMyTurn ? 'Your turn — Select a number' : `${state.round.activePlayerName}'s turn to call a number!`
                : 'Waiting for a connected player to take a turn'}
          </div>
          <div className="number-tube" role="img" aria-label={tubeNumbers.length ? `Latest called number ${tubeNumbers[0]}; recent numbers ${tubeNumbers.join(', ')}` : 'No numbers called yet'}>
            {tubeNumbers.length === 0 && <span className="tube-empty">Waiting for the first number…</span>}
            {tubeNumbers.map((number, index) => {
              const isLatest = index === 0
              const left = isLatest ? 12 : 60 + (index - 1) * 48
              return <span
                key={`${state.round?.id}-${number}`}
                className={`tube-ball tube-ball-${number % 5}${isLatest ? ' tube-ball-latest' : ''}`}
                style={{left}}
                aria-hidden="true"
              >{number}</span>
            })}
          </div>
        </div>
          {error&&<div className="error game-error">{error}</div>}
          <div className="bingo-card">{['B','I','N','G','O'].map((l)=><div className="letter" key={l}>{l}</div>)}
            {card.flatMap((row,r)=>row.map((value,c)=>{
              const selected=value==='FREE'||(typeof value==='number'&&selections.has(value))
              const called=typeof value==='number'&&history.includes(value)
              const completed=(state.self?.lines||[]).some(line =>
                (line.line_type==='row' && line.line_identifier===r) ||
                (line.line_type==='column' && line.line_identifier===c) ||
                (line.line_type==='diagonal' && ((line.line_identifier===0&&r===c)||(line.line_identifier===1&&r+c===4)))
              )
              return <button key={`${r}-${c}`} className={`bingo-cell ${value==='FREE'?'free':''} ${called?'called':''} ${selected?'selected':''} ${completed?'completed':''}`} disabled={!isMyTurn||callingNumber !== null||value==='FREE'||typeof value!=='number'||called||state.round?.status!=='active'} onClick={()=>typeof value==='number'&&!called&&selectNumber(value)}>{value==='FREE'?'★':value}</button>
            }))}
          </div>
          <div className="progress">
            <div className="progress-label"><span>Winning points (completed lines)</span><b>{Math.min(state.self?.points || 0, 5)}/5</b></div>
            <div className="progress-track" role="progressbar" aria-label="Winning points" aria-valuemin={0} aria-valuemax={5} aria-valuenow={Math.min(state.self?.points || 0, 5)}>
              <span className="progress-fill" style={{width: `${Math.min(state.self?.points || 0, 5) * 20}%`}}/>
            </div>
            <span className="calls-count">{history.length}/25 numbers called</span>
          </div>
        </section>
      </main>
    </div>{countdownOverlay}</>
  )
}

export default function App() {
  return <BrowserRouter><Routes><Route path="/" element={<Home/>}/><Route path="/room/:key" element={<RoomPage/>}/></Routes></BrowserRouter>
}
