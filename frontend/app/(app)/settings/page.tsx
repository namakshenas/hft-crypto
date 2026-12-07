"use client";

import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Waiting } from "@/components/common";
import { useLive } from "@/components/live-provider";
import { pct, toman } from "@/lib/format";
import type { Meta } from "@/lib/types";

/** One setting: its value, the key it comes from and what it does. */
type Row = { label: string; value: React.ReactNode; key?: string; help: React.ReactNode };

function SettingsTable({ rows }: { rows: Row[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="w-56">Setting</TableHead>
          <TableHead className="w-44 text-right">Value</TableHead>
          <TableHead>What it does</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow key={r.label} className="align-top">
            <TableCell>
              <div className="font-medium">{r.label}</div>
              {r.key ? <div className="font-mono text-[11px] text-muted-foreground">{r.key}</div> : null}
            </TableCell>
            <TableCell className="num font-semibold">{r.value}</TableCell>
            <TableCell className="whitespace-normal text-sm text-muted-foreground">{r.help}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

const list = (xs: string[]) => <span className="whitespace-normal font-sans font-medium">{xs.join(", ")}</span>;
const yesNo = (b: boolean) => (b ? "yes" : "no");
const feePct = (fraction: string) => pct(Number(fraction) * 100, 2, false);
const coins = (v: "*" | string[]) => (v === "*" ? "all coins" : v.length ? v.join(", ") : "none");

function sections(m: Meta) {
  const st = m.strategy, p = m.paper;
  const lev = Number(p.leverage);
  const notional = Number(p.margin_per_trade_tmn) * lev;
  const perExchange = Object.values(p.capital_split);
  const equalSplit = perExchange.length > 0 && perExchange.every((v) => v === perExchange[0]);
  const liqMove = (1 / lev - Number(p.maintenance_margin_rate)) * 100;

  const markets: Row[] = [
    { label: "Local exchanges", key: "LOCAL_EXCHANGES (.env)", value: list(m.local_exchanges),
      help: "Iranian exchanges, quoted in Toman. The only places where paper trades happen." },
    { label: "International exchanges", key: "INTERNATIONAL_EXCHANGES (.env)", value: list(m.international_exchanges),
      help: "The leaders, quoted in USDT. Used only as the price reference (fair value); never traded." },
    { label: "Coins", key: "COINS (.env)", value: list(m.coins),
      help: "Coins watched on every exchange. A coin missing on an exchange is simply skipped there." },
    { label: "Stablecoin", key: "QUOTE_STABLECOIN (.env)", value: m.quote_stablecoin,
      help: "International prices are in this coin and converted to Toman with each local exchange's own price for it." },
    { label: "Fetch interval", key: "fetch_interval_seconds", value: `${m.fetch_interval_seconds} s`,
      help: "How often all prices are fetched. Every signal, entry, exit and PnL update runs on this tick." },
    { label: "Stale after", key: "stale_threshold_seconds", value: `${m.stale_threshold_seconds} s`,
      help: "A price older than this is ignored: no signal, no entry, and an open position keeps its last value, marked stale." },
    { label: "USDT halt detection", key: "usdt_freeze_minutes", value: `${m.usdt_freeze_minutes} min`,
      help: "USDT/TMN stops trading every night by regulation. A local exchange's USDT rate is tagged halted when its price hasn't changed for this long, the market is suspended or not listed, or the exchange doesn't return it. Its last rate is then held, so fair prices are always computed." },
    { label: "USDT rate kept up to", key: "usdt_max_hold_hours", value: `${m.usdt_max_hold_hours} h`,
      help: "A held USDT rate older than this is no longer used (that exchange then has no fair price). Covers the nightly halt of about 13 hours." },
    { label: "Symbol fallbacks", key: "symbol_fallbacks", value: Object.keys(m.symbol_fallbacks).length
        ? list(Object.entries(m.symbol_fallbacks).map(([c, alt]) => `${c} → ${alt.join("/")}`)) : "none",
      help: "Other names to try when an exchange lists a coin under an old ticker (e.g. GRAM is the former TON)." },
  ];

  const capital: Row[] = [
    { label: "Starting capital", key: "capital_per_exchange_tmn", value: toman(p.starting_capital_tmn),
      help: equalSplit
        ? <>Paper money: {toman(perExchange[0])} Toman on each of the {perExchange.length} local exchanges. Equity starts here.</>
        : <>Paper money in Toman, split per exchange as shown in the exchange table below. Equity starts here.</> },
    { label: "Leverage", key: "leverage", value: `${lev}x`,
      help: "Each position controls this many times its margin. Gains and losses are magnified by the same factor." },
    { label: "Margin per trade", key: "margin_per_trade_tmn", value: toman(p.margin_per_trade_tmn),
      help: "Capital set aside for one position, on the exchange it trades on." },
    { label: "Trade size (notional)", value: toman(notional),
      help: <>Margin × leverage. Every entry walks the order book for this whole amount; fees are charged on it.</> },
    { label: "Maintenance margin", key: "maintenance_margin_rate", value: pct(Number(p.maintenance_margin_rate) * 100, 2, false),
      help: <>Used for the estimated liquidation price: about a {pct(liqMove, 1, false)} move against the position at {lev}x.</> },
  ];

  const entry: Row[] = [
    { label: "Leader move", key: "lead_min_move_pct", value: pct(st.lead_min_move_pct, 2, false),
      help: <>The international price (median of the leaders) must have moved at least this much, in the direction the local exchange has to catch up.</> },
    { label: "Leader lookback", key: "lead_lookback_seconds", value: `${st.lead_lookback_seconds} s`,
      help: "The leader move is the price now versus the price this many seconds ago (a look back, not a wait)." },
    { label: "Minimum expected net", key: "entry_min_net_pct", value: pct(st.entry_min_net_pct, 2, false),
      help: "Expected profit if the exchange catches up, at the average fill price for the whole trade, after open + close fees." },
    { label: "Usual premium window", key: "baseline_window_minutes", value: `${st.baseline_window_minutes} min`,
      help: "Each exchange's usual premium over the internationals is the average of this many minutes. Lag = premium now − usual premium." },
    { label: "Samples before trading", key: "baseline_min_samples", value: `${st.baseline_min_samples} ticks`,
      help: <>The usual premium is trusted only after this many ticks (about {Math.round((st.baseline_min_samples * m.fetch_interval_seconds) / 60)} min). Rebuilt from stored prices at startup.</> },
    { label: "Confirm ticks", key: "entry_confirm_ticks", value: st.entry_confirm_ticks,
      help: "The signal must pass this many ticks in a row on the same side before opening (1 = open on the first tick)." },
    { label: "Board flag threshold", key: "min_net_spread_pct", value: pct(m.min_net_spread_pct, 2, false),
      help: "A signal is highlighted and stored when its expected net is above this. Display only; entries use the minimum expected net above." },
  ];

  const book: Row[] = [
    { label: "Order-book levels", key: "depth_levels", value: st.depth_levels,
      help: "Levels of each book used to compute average fill prices. More levels = bigger trades can be priced; same number of requests." },
    { label: "Max bid/ask gap", key: "max_book_spread_pct", value: pct(st.max_book_spread_pct, 2, false),
      help: "Skip an exchange whose own bid/ask gap is wider than this: too illiquid to trade or to price reliably." },
    { label: "Fee type", key: "fee_type", value: m.fee_type,
      help: "Market orders pay the taker fee on both fills (open and close)." },
  ];

  const limits: Row[] = [
    { label: "Max open positions", key: "max_open_positions", value: st.max_open_positions,
      help: "No new position once this many are open, across all exchanges." },
    { label: "One position per coin", key: "one_position_per_coin", value: yesNo(st.one_position_per_coin),
      help: st.one_position_per_coin
        ? "Only one position per coin across all exchanges; the best exchange gets it."
        : "The same coin may be open on several exchanges at once, but never twice on the same exchange." },
    { label: "Cooldown", key: "cooldown_minutes", value: `${st.cooldown_minutes} min`,
      help: "After a position closes, that coin on that exchange can't reopen for this long." },
    { label: "Check margin support", key: "enforce_margin_support", value: yesNo(st.enforce_margin_support),
      help: "Only open a long or short where the exchange allows it for that coin (see the exchange table below)." },
  ];

  const exit: Row[] = [
    { label: "Take profit", value: "caught up",
      help: "Close once the exchange is back at its usual premium (lag ≥ 0 for a long, ≤ 0 for a short) and the PnL after all fees is positive." },
    { label: "Stop loss", key: "stop_loss_pct_of_margin", value: pct(st.stop_loss_pct_of_margin, 0, false),
      help: <>Close when the loss reaches this share of the margin: about a {pct(Number(st.stop_loss_pct_of_margin) / lev, 1, false)} move against the position at {lev}x.</> },
    { label: "Leader reversal", key: "leader_reversal_exit_pct",
      value: Number(st.leader_reversal_exit_pct) > 0 ? pct(st.leader_reversal_exit_pct, 0, false) : "off",
      help: Number(st.leader_reversal_exit_pct) > 0
        ? <>Close early once the leader has given back this share of the move that opened the position, measured from its price at entry: a long opened on a +{pct(Number(st.lead_min_move_pct) * 2, 1, false)} leader move closes when the leader is {pct(Number(st.lead_min_move_pct) * 2 * Number(st.leader_reversal_exit_pct) / 100, 1, false)} below its entry price. The move we bet on is fading.</>
        : "Off: positions are held until take profit, stop loss or the max holding time." },
    { label: "Max holding time", key: "max_hold_minutes", value: `${st.max_hold_minutes} min`,
      help: "Close anyway after this long (timeout). This is the default; an exchange can set its own (Max hold in the exchange table below): the fast followers catch up within ~10–20 s, Nobitex within ~1–3 min." },
    { label: "Liquidation", value: `≈ ${pct(liqMove, 1, false)}`,
      help: "If the estimated liquidation price is hit, the position closes and loses its whole margin." },
  ];

  return { markets, capital, entry, book, limits, exit };
}

export default function SettingsPage() {
  const { meta } = useLive();
  if (!meta) return <Waiting what="settings" />;
  const s = sections(meta);
  const feeRow = new Map(meta.fee_report.map((r) => [r.exchange, r]));

  return (
    <>
      <PageTitle title="Settings">
        <span className="max-w-3xl text-xs text-muted-foreground">
          Read-only. To change a value, edit <span className="font-mono">backend/config.yaml</span> (exchange and coin lists:{" "}
          <span className="font-mono">.env</span>) and restart; on the server, <span className="font-mono">git pull &amp;&amp; sudo bash deploy.sh</span>.
        </span>
      </PageTitle>

      <Section title="Entry rules" description="A position opens on one local exchange only when ALL of these pass on the same tick.">
        <SettingsTable rows={s.entry} />
      </Section>

      <Section title="Exit rules" description="An open position closes at the first of these, checked every tick.">
        <SettingsTable rows={s.exit} />
      </Section>

      <Section title="Risk limits">
        <SettingsTable rows={s.limits} />
      </Section>

      <Section title="Capital and trade size">
        <SettingsTable rows={s.capital} />
      </Section>

      <Section title="Order book and fills">
        <SettingsTable rows={s.book} />
      </Section>

      <Section title="Markets and data">
        <SettingsTable rows={s.markets} />
      </Section>

      <Section
        title="Local exchanges"
        description="Fees are placeholders until verified on each exchange. Round trip = open + close fill; gross needed = round trip + minimum expected net."
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Exchange</TableHead>
              <TableHead className="text-right">Capital</TableHead>
              <TableHead className="text-right">Maker</TableHead>
              <TableHead className="text-right">Taker</TableHead>
              <TableHead className="text-right">Round trip</TableHead>
              <TableHead className="text-right">Gross needed</TableHead>
              <TableHead>Leveraged long</TableHead>
              <TableHead>Short</TableHead>
              <TableHead>Symbol names</TableHead>
              <TableHead className="text-right" title="exchanges.<name>.max_hold_minutes, else strategy.max_hold_minutes">Max hold</TableHead>
              <TableHead className="text-right">Requests / min</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {meta.local_exchanges.map((ex) => {
              const fee = meta.fees[ex];
              const cfg = meta.exchanges[ex];
              const fr = feeRow.get(ex);
              const map = cfg ? Object.entries(cfg.symbol_map) : [];
              return (
                <TableRow key={ex}>
                  <TableCell><Ex name={ex} /></TableCell>
                  <TableCell className="num">{toman(meta.paper.capital_split[ex])}</TableCell>
                  <TableCell className="num">{fee ? feePct(fee.maker) : "—"}</TableCell>
                  <TableCell className="num">{fee ? feePct(fee.taker) : "—"}</TableCell>
                  <TableCell className="num">{fr ? pct(fr.round_trip_fee_pct, 2, false) : "—"}</TableCell>
                  <TableCell className="num font-semibold">{fr ? pct(fr.gross_needed_pct, 2, false) : "—"}</TableCell>
                  <TableCell className="text-xs">{cfg ? coins(cfg.margin_long) : "—"}</TableCell>
                  <TableCell className="text-xs">{cfg ? coins(cfg.margin_short) : "—"}</TableCell>
                  <TableCell className="text-xs">
                    {map.length ? map.map(([c, n]) => <Badge key={c} variant="outline" className="mr-1">{c} → {n}</Badge>) : <span className="text-muted-foreground">same as coin</span>}
                  </TableCell>
                  <TableCell className="num">
                    {cfg ? `${cfg.max_hold_minutes} min` : `${meta.strategy.max_hold_minutes} min`}
                    {cfg && !cfg.own_max_hold && <span className="ml-1 text-muted-foreground">(default)</span>}
                  </TableCell>
                  <TableCell className="num">{cfg?.max_requests_per_minute ? cfg.max_requests_per_minute : "not capped"}</TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </Section>
    </>
  );
}
