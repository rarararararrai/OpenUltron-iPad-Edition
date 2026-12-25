import { useRef, useEffect, useState, useCallback } from 'react';
import { useNavigate } from 'react-router';
import { MessageBubble } from './MessageBubble';
import { InputArea } from './InputArea';
import { StreamingDots } from './StreamingDots';
import { useAppStore } from '../../lib/store';
import { shouldAutoplayFinishedReply, useTtsStore } from '../../lib/tts';
import { stripThinkTags } from '../../lib/message-text';
import { PanelRightOpen, PanelRightClose, Database, MessageSquare, X } from 'lucide-react';
import { listConnectors } from '../../lib/connectors-api';
import { NeuralOrb } from '../../lib/neuralOrb';
import { OrbParams, resolveOrbState, type OrbState } from '../../lib/orbStates';

function ChatCore({ mode, label }: { mode: 'idle' | 'thinking' | 'speaking'; label: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const modeRef = useRef(mode);
  modeRef.current = mode;

  // Use the exact same WebGL2 renderer and state parameter table as voice mode.
  // Only the phase source differs: the normal chat follows its stream lifecycle.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const orb = NeuralOrb.create(canvas);
    const params = new OrbParams();
    let raf = 0;
    let last = 0;
    let state: OrbState = 'idle';
    let stateSince = 0;
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const width = Math.max(1, canvas.clientWidth);
      const height = Math.max(1, canvas.clientHeight);
      const dpr = Math.min(window.devicePixelRatio || 1, 1.6);
      const w = Math.round(width * dpr);
      const h = Math.round(height * dpr);
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      const dt = last ? Math.min((now - last) / 1000, 0.25) : 0;
      last = now;
      const phase = modeRef.current === 'thinking' ? 'thinking' : modeRef.current === 'speaking' ? 'speaking' : 'idle';
      const next = resolveOrbState({ phase, effort: 'normal', tools: 0, wakeAt: -Infinity, doneAt: -Infinity, errorAt: -Infinity, now });
      if (next !== state) { state = next; stateSince = now; }
      if (orb && !orb.contextLost) {
        orb.render({
          t: now / 1000, dt, params: params.step(state, dt), stateAge: (now - stateSince) / 1000,
          amp: 0, listen: 0, sinceWake: Infinity, sinceDone: Infinity, accent: '#ff2a1f',
        });
      } else {
        // WebGL2 is required for the full voice-mode renderer; retain a quiet
        // fallback surface rather than substituting a different animated orb.
        const ctx = canvas.getContext('2d');
        if (ctx) {
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          ctx.clearRect(0, 0, width, height);
          const g = ctx.createRadialGradient(width / 2, height / 2, 2, width / 2, height / 2, width * 0.46);
          g.addColorStop(0, 'rgba(255,170,90,.9)');
          g.addColorStop(.28, 'rgba(255,45,30,.72)');
          g.addColorStop(1, 'rgba(90,0,12,0)');
          ctx.fillStyle = g;
          ctx.fillRect(0, 0, width, height);
        }
      }
    };
    raf = requestAnimationFrame(frame);
    return () => { cancelAnimationFrame(raf); orb?.dispose(); };
  }, []);

  return (
    <section className={`ultron-chat-core-stage ${mode === 'thinking' ? 'is-thinking' : 'is-idle'}`} aria-label={`ULTRON core: ${label}`}>
      <div className="ultron-core-halo" />
      <div className="ultron-chat-core">
        <canvas ref={canvasRef} className="ultron-chat-core-canvas" aria-label="ULTRON neural core" />
      </div>
      <svg className="ultron-core-rings" viewBox="0 0 400 400" aria-hidden="true">
        <circle cx="200" cy="200" r="190" strokeWidth="6" strokeDasharray="1 8.95" />
        <circle cx="200" cy="200" r="176" strokeWidth="1.5" strokeDasharray="120 1000" className="arc" />
      </svg>
      <div className="ultron-core-caption"><span className="ultron-core-indicator" />{label}</div>
    </section>
  );
}

function getGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

export function ChatArea() {
  const activeId = useAppStore((s) => s.activeId);
  const messages = useAppStore((s) => s.messages);
  const streamState = useAppStore((s) => s.streamState);
  const systemPanelOpen = useAppStore((s) => s.systemPanelOpen);
  const toggleSystemPanel = useAppStore((s) => s.toggleSystemPanel);
  const navigate = useNavigate();
  const listRef = useRef<HTMLDivElement>(null);
  const shouldAutoScroll = useRef(true);
  const wasStreaming = useRef(false);
  const lastScrollTop = useRef(0);
  const isCurrentChatStreaming = streamState.isStreaming && streamState.conversationId === activeId;

  // Autoplay: speak a reply once it is finished, never while it streams -- a
  // partial sentence would be synthesized and then cut off by the next chunk.
  // autoSpokenId fences the message so re-renders cannot repeat it.
  const voiceOutputEnabled = useAppStore((s) => s.settings.voiceOutputEnabled);
  const ttsState = useTtsStore((s) => s.state);
  const voiceAutoplay = useAppStore((s) => s.settings.voiceAutoplay);
  // Probe the backend as soon as voice output is switched on. Without this the
  // first reply could never autoplay: `available` is only set by ensureHealth,
  // which until now ran solely from the per-message read-aloud button -- and
  // that button does not exist until a reply is already on screen.
  useEffect(() => {
    if (!voiceOutputEnabled) return;
    useTtsStore.getState().ensureHealth();
  }, [voiceOutputEnabled]);

  // Speak on the falling edge of a stream -- the moment a reply finishes -- and
  // never merely because a finished reply happens to be on screen. Opening the
  // app or switching conversations would otherwise read stale history aloud,
  // and browsers block that anyway: playback with no preceding user gesture is
  // rejected outright, so the failure would be silent in both senses.
  const streamingConversationRef = useRef<string | null>(null);
  useEffect(() => {
    const last = messages[messages.length - 1];
    const tts = useTtsStore.getState();
    const justFinished = shouldAutoplayFinishedReply(
      streamingConversationRef.current,
      activeId,
      streamState.isStreaming,
      last,
      tts.autoSpokenId,
    );
    streamingConversationRef.current = isCurrentChatStreaming ? activeId : null;

    if (!justFinished) return;
    if (!voiceOutputEnabled || !voiceAutoplay) return;

    if (!last || last.role !== 'assistant' || activeId === null) return;

    // Model loading may still be in flight when a fast reply completes. Wait
    // for the probe, then confirm that this is still the active finished reply.
    const completedConversationId = activeId;
    const completedMessageId = last.id;
    void tts.ensureHealth().then(() => {
      const app = useAppStore.getState();
      const currentTts = useTtsStore.getState();
      const currentLast = app.messages[app.messages.length - 1];
      if (app.activeId !== completedConversationId || app.streamState.isStreaming) return;
      if (!app.settings.voiceOutputEnabled || !app.settings.voiceAutoplay) return;
      if (currentLast?.id !== completedMessageId || currentTts.available !== true) return;
      if (currentTts.autoSpokenId === completedMessageId) return;

      const text = stripThinkTags(currentLast.content);
      if (!text) return;
      currentTts.markAutoSpoken(completedMessageId);
      void currentTts.speak(completedMessageId, text);
    });
  }, [activeId, messages, streamState.isStreaming, isCurrentChatStreaming, voiceOutputEnabled, voiceAutoplay]);
  const currentStreamContent = isCurrentChatStreaming ? streamState.content : '';

  // Check if any data sources are connected
  const [hasConnectedSources, setHasConnectedSources] = useState<boolean | null>(null);
  const [bannerDismissed, setBannerDismissed] = useState(false);

  useEffect(() => {
    listConnectors()
      .then((list) => setHasConnectedSources(list.some((c) => c.connected)))
      .catch(() => setHasConnectedSources(null));
  }, []);

  useEffect(() => {
    // Sending a message always pins the view to the bottom, even if the
    // user had scrolled up to read earlier messages.
    if (isCurrentChatStreaming && !wasStreaming.current) {
      shouldAutoScroll.current = true;
    }
    wasStreaming.current = isCurrentChatStreaming;
    if (shouldAutoScroll.current && listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [messages, currentStreamContent, isCurrentChatStreaming]);

  const handleScroll = () => {
    if (!listRef.current) return;
    const { scrollTop, scrollHeight, clientHeight } = listRef.current;
    const distance = scrollHeight - scrollTop - clientHeight;
    const scrolledUp = scrollTop < lastScrollTop.current;
    lastScrollTop.current = scrollTop;
    if (scrolledUp && distance >= 1) {
      // Any upward scroll away from the bottom stops autoscroll immediately,
      // so streaming content never fights the user (no jitter). Sub-1px
      // upward movement (elastic bounce settling at the bottom) is ignored.
      shouldAutoScroll.current = false;
    } else if (!scrolledUp) {
      // Re-engage when scrolled back to the bottom. < 2 rather than < 1:
      // at fractional zoom levels the at-bottom residual can reach 1px,
      // which would otherwise leave autoscroll permanently disengaged.
      shouldAutoScroll.current = distance < 2;
    }
  };

  const isEmpty = messages.length === 0 && !isCurrentChatStreaming;

  const PanelIcon = systemPanelOpen ? PanelRightClose : PanelRightOpen;
  const coreMode = isCurrentChatStreaming ? 'thinking' : ttsState === 'loading' || ttsState === 'speaking' ? 'speaking' : 'idle';
  const coreLabel = isCurrentChatStreaming ? 'PROCESSING' : coreMode === 'speaking' ? 'SPEAKING' : 'ONLINE';

  return (
    <div className="ultron-chat-area flex flex-col h-full">
      {/* Toggle bar */}
      <div className="flex items-center justify-end px-3 py-1.5 shrink-0">
        <button
          onClick={toggleSystemPanel}
          className="p-1.5 rounded-md transition-colors cursor-pointer"
          style={{ color: 'var(--color-text-tertiary)' }}
          title={`${systemPanelOpen ? 'Hide' : 'Show'} system panel (${navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'}+I)`}
        >
          <PanelIcon size={16} />
        </button>
      </div>

      <ChatCore mode={coreMode} label={coreLabel} />
      {/* Data sources banner */}
      {hasConnectedSources === false && !bannerDismissed && (
        <div
          className="mx-4 mb-2 flex items-center gap-3 px-4 py-3 rounded-lg text-sm shrink-0"
          style={{
            background: 'var(--color-accent-subtle)',
            border: '1px solid var(--color-border)',
          }}
        >
          <Database size={16} style={{ color: 'var(--color-accent)', flexShrink: 0 }} />
          <span style={{ color: 'var(--color-text-secondary)', flex: 1 }}>
            Connect your data sources (Gmail, iMessage, Slack, etc.) to get personalized answers.
          </span>
          <button
            onClick={() => navigate('/data-sources')}
            className="px-3 py-1 rounded text-xs font-medium cursor-pointer"
            style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: 'none' }}
          >
            Connect
          </button>
          <button
            onClick={() => setBannerDismissed(true)}
            className="p-1 rounded cursor-pointer"
            style={{ color: 'var(--color-text-tertiary)', background: 'transparent', border: 'none' }}
          >
            <X size={14} />
          </button>
        </div>
      )}
      <div
        ref={listRef}
        onScroll={handleScroll}
        className="flex-1 overflow-y-auto"
      >
        <div className="ultron-chat-transcript max-w-[var(--chat-max-width)] mx-auto w-full px-4 py-5">
          {isEmpty ? (
            <div className="ultron-chat-welcome">
              <h2>{getGreeting()}, operator.</h2>
              <p>NEURAL INTERFACE ONLINE <span>·</span> Awaiting your command.</p>
              <div className="ultron-chat-shortcuts">
                <button onClick={() => navigate('/data-sources')}><Database size={14} /> Connect Data Sources</button>
                <button onClick={() => { navigate('/data-sources'); setTimeout(() => window.dispatchEvent(new CustomEvent('switch-tab', { detail: 'messaging' })), 100); }}><MessageSquare size={14} /> Messaging Channels</button>
              </div>
            </div>
          ) : (
            <>
              {messages.map((msg, i) => {
                const isLastAssistant = i === messages.length - 1 && msg.role === 'assistant';
                return <MessageBubble key={msg.id} message={msg} isLive={isLastAssistant && isCurrentChatStreaming} />;
              })}
              {(() => {
                if (!isCurrentChatStreaming || streamState.content !== '') return null;
                const last = messages[messages.length - 1];
                if (last?.role === 'assistant' && last.isResearch) return null;
                return <div className="flex justify-start mb-4"><StreamingDots phase={streamState.phase} /></div>;
              })()}
            </>
          )}
        </div>
      </div>
      <InputArea />
    </div>
  );
}
