import React, { useEffect, useState, useCallback } from "react";
import { Link } from "react-router-dom";
import Navbar from "../components/Navbar";
import { api, fmtUSD, formatApiError, imageUrl, CATEGORY_IMAGES } from "../lib/api";
import { useAuth } from "../contexts/AuthContext";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Progress } from "../components/ui/progress";
import { Badge } from "../components/ui/badge";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogFooter } from "../components/ui/dialog";
import { Plus, DollarSign, Wallet, TrendingUp, Send, ShieldCheck, ShieldAlert, Clock as ClockIcon } from "lucide-react";
import { toast } from "sonner";

export default function Dashboard() {
  const { user } = useAuth();
  const [summary, setSummary] = useState(null);
  const [campaigns, setCampaigns] = useState([]);
  const [payouts, setPayouts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [payoutOpen, setPayoutOpen] = useState(false);
  const [selected, setSelected] = useState(null);
  const [amount, setAmount] = useState("");
  const [paypalEmail, setPaypalEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, c, p] = await Promise.all([
        api.get("/dashboard/summary"),
        api.get("/campaigns", { params: { mine: true } }),
        api.get("/payouts/mine"),
      ]);
      setSummary(s.data);
      setCampaigns(c.data);
      setPayouts(p.data);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const openPayout = (c) => {
    setSelected(c);
    setAmount(String(c.available_for_payout || 0));
    setPaypalEmail("");
    setPayoutOpen(true);
  };

  const submitPayout = async () => {
    if (!selected) return;
    setSubmitting(true);
    try {
      await api.post("/payouts/request", {
        campaign_id: selected.id,
        amount_requested: Number(amount),
        payout_paypal_email: paypalEmail,
      });
      toast.success("Payout request submitted");
      setPayoutOpen(false);
      await load();
    } catch (e) {
      toast.error(formatApiError(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-background">
      <Navbar />
      <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-10 lg:py-14">
        <div className="flex items-end justify-between mb-8">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-emerald-600 mb-2">
              Fundraiser dashboard
            </p>
            <h1 className="font-heading text-3xl sm:text-4xl font-bold text-blue-900 tracking-tight">
              Your campaigns
            </h1>
          </div>
          <Button
            asChild
            className="rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white"
            data-testid="dashboard-create-campaign-button"
          >
            <Link to="/campaigns/new">
              <Plus className="h-4 w-4 mr-1.5" /> New campaign
            </Link>
          </Button>
        </div>

        <KycBanner user={user} />

        {/* Stats */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-10">
          <Stat
            icon={<DollarSign className="h-4 w-4" />}
            label="Total raised (gross)"
            value={fmtUSD(summary?.gross_total)}
            testid="stat-gross"
          />
          <Stat
            icon={<TrendingUp className="h-4 w-4" />}
            label="Net earned"
            value={fmtUSD(summary?.net_total)}
            testid="stat-net"
          />
          <Stat
            icon={<Wallet className="h-4 w-4" />}
            label="Available for payout"
            value={fmtUSD(summary?.available_for_payout)}
            accent
            testid="stat-available"
          />
          <Stat
            icon={<Send className="h-4 w-4" />}
            label="Pending payouts"
            value={summary?.pending_payouts ?? 0}
            testid="stat-pending"
          />
        </div>

        {/* Campaigns list */}
        <h2 className="font-heading text-xl font-semibold text-blue-900 mb-4">Campaigns</h2>
        {loading ? (
          <div className="text-slate-500">Loading…</div>
        ) : campaigns.length === 0 ? (
          <div className="bg-white border border-slate-200 rounded-2xl p-10 text-center" data-testid="dashboard-empty">
            <p className="text-slate-600 mb-4">You haven&apos;t created any campaigns yet.</p>
            <Button asChild className="rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white">
              <Link to="/campaigns/new">Start your first campaign</Link>
            </Button>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
            {campaigns.map((c) => {
              const pct = Math.min(
                100,
                (Number(c.current_balance_gross || 0) / Number(c.goal_amount || 1)) * 100
              );
              const img = imageUrl(c.image_url) || CATEGORY_IMAGES[c.category];
              return (
                <div
                  key={c.id}
                  className="bg-white border border-slate-200 rounded-2xl overflow-hidden"
                  data-testid={`my-campaign-${c.id}`}
                >
                  <div className="flex">
                    <div className="w-32 h-32 bg-slate-100 shrink-0">
                      <img src={img} alt={c.title} className="w-full h-full object-cover" />
                    </div>
                    <div className="flex-1 p-4 min-w-0">
                      <div className="flex items-start justify-between gap-2">
                        <Link
                          to={`/campaigns/${c.id}`}
                          className="font-heading font-semibold text-slate-900 hover:text-blue-900 line-clamp-1"
                        >
                          {c.title}
                        </Link>
                        <StatusBadge status={c.status} />
                      </div>
                      <p className="text-xs text-slate-500 mt-0.5">{c.category}</p>
                      <Progress
                        value={pct}
                        className="h-2 mt-3 bg-slate-100 [&>div]:bg-emerald-500"
                      />
                      <div className="flex justify-between text-xs text-slate-600 mt-1.5">
                        <span>{fmtUSD(c.current_balance_gross)}</span>
                        <span>{pct.toFixed(0)}%</span>
                      </div>
                    </div>
                  </div>
                  <div className="border-t border-slate-100 px-4 py-3 flex items-center justify-between bg-slate-50/50">
                    <div className="text-xs">
                      <p className="text-slate-500">Available for payout</p>
                      <p className="font-heading font-bold text-emerald-700 text-base">
                        {fmtUSD(c.available_for_payout)}
                      </p>
                    </div>
                    <Button
                      size="sm"
                      onClick={() => openPayout(c)}
                      disabled={(c.available_for_payout || 0) <= 0}
                      className="rounded-lg bg-blue-900 hover:bg-blue-950 text-white"
                      data-testid={`request-payout-${c.id}`}
                    >
                      Request payout
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Payouts */}
        <h2 className="font-heading text-xl font-semibold text-blue-900 mb-4 mt-12">Payout history</h2>
        {payouts.length === 0 ? (
          <div className="bg-white border border-slate-200 rounded-2xl p-6 text-sm text-slate-500" data-testid="payouts-empty">
            No payout requests yet.
          </div>
        ) : (
          <div className="bg-white border border-slate-200 rounded-2xl overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-slate-500 text-xs uppercase tracking-wider">
                <tr>
                  <th className="text-left px-4 py-3">Campaign</th>
                  <th className="text-left px-4 py-3">PayPal Email</th>
                  <th className="text-right px-4 py-3">Amount</th>
                  <th className="text-left px-4 py-3">Status</th>
                  <th className="text-left px-4 py-3">Requested</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100" data-testid="payouts-table-body">
                {payouts.map((p) => (
                  <tr key={p.payout_id}>
                    <td className="px-4 py-3 text-slate-900">{p.campaign_title}</td>
                    <td className="px-4 py-3 text-slate-600">{p.payout_paypal_email}</td>
                    <td className="px-4 py-3 text-right font-semibold">{fmtUSD(p.amount_requested)}</td>
                    <td className="px-4 py-3"><PayoutStatusBadge status={p.payout_status} /></td>
                    <td className="px-4 py-3 text-slate-500 text-xs">
                      {new Date(p.requested_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </main>

      {/* Payout Dialog */}
      <Dialog open={payoutOpen} onOpenChange={setPayoutOpen}>
        <DialogContent className="rounded-2xl" data-testid="payout-dialog">
          <DialogHeader>
            <DialogTitle className="font-heading text-blue-900">Request payout</DialogTitle>
          </DialogHeader>
          <div className="space-y-4">
            <div className="rounded-xl bg-slate-50 border border-slate-200 px-4 py-3 text-sm">
              <p className="text-slate-500 text-xs">Available</p>
              <p className="font-heading font-bold text-emerald-700 text-lg">
                {fmtUSD(selected?.available_for_payout)}
              </p>
            </div>
            <div>
              <Label htmlFor="amount">Amount to withdraw</Label>
              <Input
                id="amount"
                type="number"
                step="0.01"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                className="mt-1 rounded-xl"
                data-testid="payout-amount-input"
              />
            </div>
            <div>
              <Label htmlFor="paypal">Your personal PayPal email</Label>
              <Input
                id="paypal"
                type="email"
                value={paypalEmail}
                onChange={(e) => setPaypalEmail(e.target.value)}
                placeholder="you@paypal.com"
                className="mt-1 rounded-xl"
                data-testid="payout-paypal-email-input"
              />
            </div>
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setPayoutOpen(false)}
              className="rounded-xl"
              data-testid="payout-cancel-button"
            >
              Cancel
            </Button>
            <Button
              onClick={submitPayout}
              disabled={submitting || !amount || !paypalEmail}
              className="rounded-xl bg-blue-900 hover:bg-blue-950 text-white"
              data-testid="payout-submit-button"
            >
              {submitting ? "Submitting…" : "Submit request"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function Stat({ icon, label, value, accent, testid }) {
  return (
    <div
      className={`rounded-2xl border p-5 ${
        accent ? "bg-emerald-50 border-emerald-100" : "bg-white border-slate-200"
      }`}
      data-testid={testid}
    >
      <div className={`inline-flex items-center gap-1.5 text-xs font-semibold ${accent ? "text-emerald-700" : "text-slate-500"} mb-2`}>
        {icon}
        {label}
      </div>
      <p className="font-heading text-2xl font-bold text-blue-900">{value}</p>
    </div>
  );
}

function StatusBadge({ status }) {
  const map = {
    Active: "bg-emerald-50 text-emerald-700 border-emerald-100",
    Pending: "bg-amber-50 text-amber-700 border-amber-100",
    Paused: "bg-slate-100 text-slate-700 border-slate-200",
    Completed: "bg-blue-50 text-blue-700 border-blue-100",
  };
  return (
    <Badge className={`${map[status] || map.Pending} border rounded-full px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider`}>
      {status}
    </Badge>
  );
}

function PayoutStatusBadge({ status }) {
  const map = {
    Pending: "bg-amber-50 text-amber-700",
    Approved: "bg-blue-50 text-blue-700",
    Paid: "bg-emerald-50 text-emerald-700",
    Rejected: "bg-red-50 text-red-700",
  };
  return (
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${map[status]}`}>
      {status}
    </span>
  );
}

function KycBanner({ user }) {
  if (!user) return null;
  const s = user.kyc_status || "none";
  if (s === "verified") return null;
  const cfg = {
    none: {
      icon: <ShieldAlert className="h-5 w-5 text-amber-600" />,
      title: "Verify your identity to enable payouts",
      body: "Upload a government-issued ID and your legal name. We review submissions within 1–2 business days.",
      cta: "Verify identity",
      tone: "bg-amber-50 border-amber-200",
      titleColor: "text-amber-900",
      bodyColor: "text-amber-800",
    },
    pending: {
      icon: <ClockIcon className="h-5 w-5 text-blue-700" />,
      title: "Identity verification under review",
      body: "We'll notify you by email once review is complete. You can still create campaigns and request payouts in the meantime — approvals require verification.",
      cta: "View status",
      tone: "bg-blue-50 border-blue-200",
      titleColor: "text-blue-900",
      bodyColor: "text-blue-800",
    },
    rejected: {
      icon: <ShieldAlert className="h-5 w-5 text-red-600" />,
      title: "Identity verification needs attention",
      body: user.kyc_rejection_reason || "Please resubmit with a clearer document.",
      cta: "Resubmit",
      tone: "bg-red-50 border-red-200",
      titleColor: "text-red-900",
      bodyColor: "text-red-800",
    },
  };
  const c = cfg[s] || cfg.none;
  return (
    <div className={`mb-8 rounded-2xl border p-5 flex items-start gap-4 ${c.tone}`} data-testid="dashboard-kyc-banner">
      <div className="mt-0.5">{c.icon}</div>
      <div className="flex-1 min-w-0">
        <p className={`font-heading font-semibold ${c.titleColor}`}>{c.title}</p>
        <p className={`text-sm mt-1 ${c.bodyColor}`}>{c.body}</p>
      </div>
      <Button asChild className="rounded-xl bg-blue-900 hover:bg-blue-950 text-white shrink-0" data-testid="dashboard-kyc-cta">
        <Link to="/kyc">{c.cta}</Link>
      </Button>
    </div>
  );
}

