import {
  Check,
  KeyRound,
  Lock,
  LogOut,
  ShieldCheck,
  Trash2,
  UserPlus,
  Users,
} from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Card, CardHeader } from '../components/common/Card';
import { ConfirmDialog } from '../components/common/ConfirmDialog';
import { DEMO_MODE_DISABLED_ACTION_MESSAGE } from '../config/demoMode';
import {
  apiClient,
  formatApiErrorMessage,
  type WorkspaceMembershipDto,
} from '../services/apiClient';
import { useWorkspace } from '../state/WorkspaceContext';
import type { WorkspaceRole, WorkspaceSettings } from '../types/domain';

const WORKSPACE_ROLE_OPTIONS: WorkspaceRole[] = [
  'WORKSPACE_ADMIN',
  'REVIEWER',
  'UPLOADER',
  'VIEWER',
];

export function SettingsPage() {
  const {
    isDemoMode,
    currentUser,
    activeWorkspaceId,
    activeWorkspaceRole,
    settings,
    localUiPrefs,
    updateLocalUiPrefs,
    updateSettingsAction,
    changePasswordAction,
    logoutAll,
    mutationInFlight,
  } = useWorkspace();

  const [form, setForm] = useState<WorkspaceSettings>(settings);
  const [roundingInput, setRoundingInput] = useState<string>(
    String(settings.roundingTolerance ?? 1)
  );
  const [savedNotice, setSavedNotice] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  // Account password & session controls
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [passwordStatus, setPasswordStatus] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [confirmLogoutAll, setConfirmLogoutAll] = useState(false);

  // Workspace memberships
  const [memberships, setMemberships] = useState<WorkspaceMembershipDto[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [membersError, setMembersError] = useState<string | null>(null);
  const [membersActionNotice, setMembersActionNotice] = useState<string | null>(
    null
  );
  const [inviteEmail, setInviteEmail] = useState('');
  const [inviteRole, setInviteRole] = useState<WorkspaceRole>('REVIEWER');
  const [membersBusy, setMembersBusy] = useState(false);
  const [pendingRemoveMember, setPendingRemoveMember] =
    useState<WorkspaceMembershipDto | null>(null);

  const isWorkspaceAdmin =
    !isDemoMode && activeWorkspaceRole === 'WORKSPACE_ADMIN';
  const canViewMembers =
    !isDemoMode &&
    Boolean(activeWorkspaceId) &&
    (activeWorkspaceRole === 'WORKSPACE_ADMIN' ||
      activeWorkspaceRole === 'REVIEWER' ||
      activeWorkspaceRole === 'VIEWER');

  useEffect(() => {
    setForm(settings);
    setRoundingInput(String(settings.roundingTolerance ?? 1));
    setSaveError(null);
    setSavedNotice(false);
  }, [settings, activeWorkspaceId]);

  const loadMemberships = useCallback(
    async (signal?: AbortSignal) => {
      if (!canViewMembers || !activeWorkspaceId) {
        setMemberships([]);
        setMembersError(null);
        return;
      }
      setMembersLoading(true);
      setMembersError(null);
      try {
        const res = await apiClient.listWorkspaceMemberships(
          activeWorkspaceId,
          signal
        );
        setMemberships(res.items);
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        setMembersError(formatApiErrorMessage(err));
      } finally {
        setMembersLoading(false);
      }
    },
    [activeWorkspaceId, canViewMembers]
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadMemberships(controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadMemberships]);

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    if (isDemoMode || !isWorkspaceAdmin) return;
    setSaveError(null);

    const cleanLegalName = form.legalEntityName.trim();
    if (!cleanLegalName) {
      setSaveError('Legal entity name is required.');
      return;
    }
    const cleanGstin = form.companyGstin.trim().toUpperCase();
    if (
      cleanGstin &&
      !/^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/.test(cleanGstin)
    ) {
      setSaveError('Company GSTIN must be a valid 15-character Indian GSTIN.');
      return;
    }
    const cleanPan = form.companyPan.trim().toUpperCase();
    if (cleanPan && !/^[A-Z]{5}[0-9]{4}[A-Z]$/.test(cleanPan)) {
      setSaveError('Company PAN must be a valid 10-character Indian PAN.');
      return;
    }

    const parsedTolerance = Number(roundingInput);
    if (
      !Number.isFinite(parsedTolerance) ||
      parsedTolerance < 0 ||
      parsedTolerance > 10
    ) {
      setSaveError('Rounding tolerance must be between 0.00 and 10.00.');
      return;
    }

    try {
      await updateSettingsAction({
        legalEntityName: cleanLegalName,
        companyGstin: cleanGstin || null,
        companyPan: cleanPan || null,
        registeredAddress: form.registeredAddress.trim(),
        enableDuplicateWarnings: form.enableDuplicateWarnings,
        autoFlagTaxMismatch: form.autoFlagTaxMismatch,
        roundingTolerance: parsedTolerance.toFixed(2),
        notifyFlaggedInvoices: form.notifyFlaggedInvoices,
        notifyDailyDigest: form.notifyDailyDigest,
        notifyDuplicateAlerts: form.notifyDuplicateAlerts,
      });
      setSavedNotice(true);
      setTimeout(() => setSavedNotice(false), 2500);
    } catch (err) {
      setSaveError(formatApiErrorMessage(err));
    }
  };

  const handlePasswordChange = async (e: FormEvent) => {
    e.preventDefault();
    if (isDemoMode) return;
    setPasswordError(null);
    setPasswordStatus(null);

    const nonWsLength = newPassword.replace(/\s+/g, '').length;
    if (nonWsLength < 12) {
      setPasswordError(
        'New password must contain at least 12 non-whitespace characters.'
      );
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError('New password and confirmation do not match.');
      return;
    }
    if (newPassword === currentPassword) {
      setPasswordError('New password must differ from your current password.');
      return;
    }

    try {
      const res = await changePasswordAction(currentPassword, newPassword);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      setPasswordStatus(
        res.revokedOtherSessions > 0
          ? `Password updated and ${res.revokedOtherSessions} other active session(s) signed out.`
          : 'Password updated and current session rotated.'
      );
    } catch (err) {
      setPasswordError(formatApiErrorMessage(err));
    }
  };

  const handleLogoutAll = async () => {
    if (isDemoMode) return;
    setPasswordError(null);
    setPasswordStatus(null);
    try {
      await logoutAll();
    } catch (err) {
      setConfirmLogoutAll(false);
      setPasswordError(formatApiErrorMessage(err));
    }
  };

  const handleAddMember = async (e: FormEvent) => {
    e.preventDefault();
    if (!isWorkspaceAdmin || !activeWorkspaceId || membersBusy) return;
    setMembersError(null);
    setMembersActionNotice(null);

    const trimmedEmail = inviteEmail.trim().toLowerCase();
    if (!trimmedEmail || !trimmedEmail.includes('@')) {
      setMembersError('Enter a valid user email address.');
      return;
    }

    setMembersBusy(true);
    try {
      await apiClient.addWorkspaceMembership(activeWorkspaceId, {
        email: trimmedEmail,
        role: inviteRole,
      });
      setInviteEmail('');
      setMembersActionNotice(`Added ${trimmedEmail} as ${inviteRole}.`);
      await loadMemberships();
    } catch (err) {
      setMembersError(formatApiErrorMessage(err));
    } finally {
      setMembersBusy(false);
    }
  };

  const handleUpdateMembership = async (
    membershipId: string,
    payload: { role?: WorkspaceRole; status?: 'ACTIVE' | 'SUSPENDED' }
  ) => {
    if (!isWorkspaceAdmin || !activeWorkspaceId || membersBusy) return;
    setMembersError(null);
    setMembersActionNotice(null);
    setMembersBusy(true);
    try {
      await apiClient.updateWorkspaceMembership(
        activeWorkspaceId,
        membershipId,
        payload
      );
      setMembersActionNotice('Workspace membership updated.');
      await loadMemberships();
    } catch (err) {
      setMembersError(formatApiErrorMessage(err));
    } finally {
      setMembersBusy(false);
    }
  };

  const handleRemoveMembership = async (
    membershipId: string,
    memberEmail: string
  ) => {
    if (!isWorkspaceAdmin || !activeWorkspaceId || membersBusy) return;
    setMembersError(null);
    setMembersActionNotice(null);
    setMembersBusy(true);
    try {
      await apiClient.removeWorkspaceMembership(activeWorkspaceId, membershipId);
      setMembersActionNotice(`Removed ${memberEmail} from workspace.`);
      await loadMemberships();
    } catch (err) {
      setMembersError(formatApiErrorMessage(err));
    } finally {
      setMembersBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <form onSubmit={handleSave} className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">
              Workspace Settings
            </h2>
            <p className="text-xs text-slate-500">
              Server-persisted accounting, GST entity, and notification settings
              for this workspace.
            </p>
          </div>

          <button
            type="submit"
            disabled={!isWorkspaceAdmin || mutationInFlight}
            title={isDemoMode ? DEMO_MODE_DISABLED_ACTION_MESSAGE : undefined}
            className="inline-flex h-10 items-center gap-1.5 rounded-lg bg-indigo-600 px-4 text-xs font-semibold text-white hover:bg-indigo-700 whitespace-nowrap disabled:cursor-not-allowed disabled:opacity-50"
          >
            {savedNotice ? (
              <>
                <Check className="h-3.5 w-3.5" />
                Settings Saved
              </>
            ) : mutationInFlight ? (
              'Saving...'
            ) : (
              'Save Workspace Settings'
            )}
          </button>
        </div>

        {!isWorkspaceAdmin && (
          <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-100 px-4 py-2.5 text-xs text-slate-700">
            <Lock className="h-4 w-4 shrink-0 text-slate-500" />
            <span>
              {isDemoMode ? (
                <>
                  <strong>Demo Mode (Sample Data):</strong> Workspace settings
                  and account actions cannot be modified or saved in read-only
                  demo preview.
                </>
              ) : (
                <>
                  Read-only workspace settings: only a{' '}
                  <strong>Workspace Admin</strong> can modify persisted
                  workspace preferences.
                </>
              )}
            </span>
          </div>
        )}

        {saveError && (
          <div
            role="alert"
            className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-900"
          >
            {saveError}
          </div>
        )}

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader
              title="Workspace Profile"
              subtitle="Active tenant workspace identity (read-only)"
            />
            <div className="space-y-4 p-5 text-xs">
              <div>
                <label className="block font-medium text-slate-700">
                  Workspace Name
                </label>
                <input
                  type="text"
                  readOnly
                  value={form.workspaceName}
                  className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-slate-700"
                />
              </div>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="block font-medium text-slate-700">
                    Firm Type
                  </label>
                  <input
                    type="text"
                    readOnly
                    value={form.firmType}
                    className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-slate-700"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700">
                    Workspace Code
                  </label>
                  <input
                    type="text"
                    readOnly
                    value={form.workspaceCode}
                    className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 font-mono text-slate-700"
                  />
                </div>
              </div>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Company Information"
              subtitle="Indian GST legal entity details persisted to workspace_settings"
            />
            <div className="space-y-4 p-5 text-xs">
              <div>
                <label className="block font-medium text-slate-700">
                  Legal Entity Name
                </label>
                <input
                  type="text"
                  disabled={!isWorkspaceAdmin}
                  value={form.legalEntityName}
                  onChange={(e) =>
                    setForm((p) => ({ ...p, legalEntityName: e.target.value }))
                  }
                  className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 px-3 text-slate-900 focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
                />
              </div>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="block font-medium text-slate-700">
                    Company GSTIN
                  </label>
                  <input
                    type="text"
                    disabled={!isWorkspaceAdmin}
                    value={form.companyGstin}
                    onChange={(e) =>
                      setForm((p) => ({ ...p, companyGstin: e.target.value }))
                    }
                    className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 px-3 font-mono text-slate-900 focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700">
                    Company PAN
                  </label>
                  <input
                    type="text"
                    disabled={!isWorkspaceAdmin}
                    value={form.companyPan}
                    onChange={(e) =>
                      setForm((p) => ({ ...p, companyPan: e.target.value }))
                    }
                    className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 px-3 font-mono text-slate-900 focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
                  />
                </div>
              </div>
              <div>
                <label className="block font-medium text-slate-700">
                  Registered Address
                </label>
                <input
                  type="text"
                  disabled={!isWorkspaceAdmin}
                  value={form.registeredAddress}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      registeredAddress: e.target.value,
                    }))
                  }
                  className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 px-3 text-slate-900 focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
                />
              </div>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Invoice Verification Preferences"
              subtitle="Controls governing review workflow and reconciliation checks"
            />
            <div className="divide-y divide-slate-100 px-5 py-2 text-xs">
              <div className="flex items-start justify-between gap-4 py-3.5">
                <div>
                  <div className="flex items-center gap-1.5 font-semibold text-slate-900">
                    <Lock className="h-3.5 w-3.5 text-emerald-600" />
                    <span>Mandatory Human Review Gate</span>
                  </div>
                  <p className="mt-1 text-slate-500">
                    Product Principle: Invoices never automatically become
                    verified accounting records without explicit human sign-off.
                  </p>
                </div>
                <span className="shrink-0 text-xs font-semibold text-emerald-700">
                  Enforced
                </span>
              </div>

              <label className="flex cursor-pointer items-start justify-between gap-4 py-3.5">
                <div>
                  <p className="font-semibold text-slate-900">
                    Duplicate Invoice Warnings
                  </p>
                  <p className="mt-1 text-slate-500">
                    Produce advisory warnings on potential duplicate bills
                    without auto-rejecting.
                  </p>
                </div>
                <input
                  type="checkbox"
                  disabled={!isWorkspaceAdmin}
                  checked={form.enableDuplicateWarnings}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      enableDuplicateWarnings: e.target.checked,
                    }))
                  }
                  className="mt-1 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
              </label>

              <label className="flex cursor-pointer items-start justify-between gap-4 py-3.5">
                <div>
                  <p className="font-semibold text-slate-900">
                    Highlight Tax / Total Arithmetic Mismatch
                  </p>
                  <p className="mt-1 text-slate-500">
                    Surface reconciliation variance banners when Taxable + GST
                    differs from Total beyond tolerance.
                  </p>
                </div>
                <input
                  type="checkbox"
                  disabled={!isWorkspaceAdmin}
                  checked={form.autoFlagTaxMismatch}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      autoFlagTaxMismatch: e.target.checked,
                    }))
                  }
                  className="mt-1 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
              </label>

              <div className="flex items-center justify-between gap-4 py-3.5">
                <div>
                  <p className="font-semibold text-slate-900">
                    Rounding Tolerance (INR)
                  </p>
                  <p className="mt-1 text-slate-500">
                    Permitted paisa/rupee rounding difference (0.00–10.00 INR)
                    before flagging VARIANCE_DETECTED.
                  </p>
                </div>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="10"
                  disabled={!isWorkspaceAdmin}
                  value={roundingInput}
                  onChange={(e) => setRoundingInput(e.target.value)}
                  className="h-9 w-24 rounded-lg border border-slate-200 px-2.5 text-right font-mono text-xs disabled:bg-slate-50"
                />
              </div>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Regional & Tax Preferences"
              subtitle="Configured for initial India market launch"
            />
            <div className="grid grid-cols-1 gap-4 p-5 text-xs sm:grid-cols-2">
              <div>
                <label className="block font-medium text-slate-700">
                  Currency
                </label>
                <input
                  type="text"
                  readOnly
                  value="INR (₹) — Indian Rupee"
                  className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-slate-700"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">
                  Financial Year
                </label>
                <input
                  type="text"
                  readOnly
                  value={form.financialYear}
                  className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-slate-700"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">
                  Date Format
                </label>
                <input
                  type="text"
                  readOnly
                  value={form.dateFormat}
                  className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-slate-700"
                />
              </div>
              <div>
                <label className="block font-medium text-slate-700">
                  Tax Regime
                </label>
                <input
                  type="text"
                  readOnly
                  value={form.taxRegime}
                  className="mt-1.5 h-10 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 text-slate-700"
                />
              </div>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Notification Preferences"
              subtitle="Workspace alert toggles stored on server"
            />
            <div className="divide-y divide-slate-100 px-5 py-2 text-xs">
              <label className="flex cursor-pointer items-center justify-between py-3.5">
                <span className="font-medium text-slate-800">
                  Alert on newly flagged invoices
                </span>
                <input
                  type="checkbox"
                  disabled={!isWorkspaceAdmin}
                  checked={form.notifyFlaggedInvoices}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      notifyFlaggedInvoices: e.target.checked,
                    }))
                  }
                  className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                />
              </label>
              <label className="flex cursor-pointer items-center justify-between py-3.5">
                <span className="font-medium text-slate-800">
                  Alert on duplicate invoice warnings
                </span>
                <input
                  type="checkbox"
                  disabled={!isWorkspaceAdmin}
                  checked={form.notifyDuplicateAlerts}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      notifyDuplicateAlerts: e.target.checked,
                    }))
                  }
                  className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                />
              </label>
              <label className="flex cursor-pointer items-center justify-between py-3.5">
                <span className="font-medium text-slate-800">
                  Daily review queue digest
                </span>
                <input
                  type="checkbox"
                  disabled={!isWorkspaceAdmin}
                  checked={form.notifyDailyDigest}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      notifyDailyDigest: e.target.checked,
                    }))
                  }
                  className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                />
              </label>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Browser-Only UI Preferences"
              subtitle="Stored strictly in local browser storage (not synced to server)"
            />
            <div className="space-y-4 p-5 text-xs">
              <label className="flex cursor-pointer items-center justify-between rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3">
                <div>
                  <p className="font-medium text-slate-900">
                    Compact Ledger Table Rows
                  </p>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    Reduces vertical padding in Invoices and Suppliers tables
                    for this browser only.
                  </p>
                </div>
                <input
                  type="checkbox"
                  checked={localUiPrefs.compactTables}
                  onChange={(e) =>
                    updateLocalUiPrefs({
                      ...localUiPrefs,
                      compactTables: e.target.checked,
                    })
                  }
                  className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                />
              </label>

              <div className="flex items-start gap-2.5 rounded-lg border border-slate-200 bg-slate-50 p-3 text-slate-600">
                <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                <p className="leading-relaxed">
                  Authentication uses HttpOnly cookies with CSRF header
                  protection; no session secrets are stored in browser
                  localStorage.
                </p>
              </div>
            </div>
          </Card>
        </div>
      </form>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader
            title="Account Security & Sessions"
            subtitle="Rotate your password or revoke all active sessions across devices"
          />
          <div className="space-y-5 p-5 text-xs">
            <form onSubmit={handlePasswordChange} className="space-y-3">
              <div className="flex items-center gap-1.5 font-semibold text-slate-900">
                <KeyRound className="h-3.5 w-3.5 text-indigo-600" />
                <span>Change Account Password</span>
              </div>

              {passwordError && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-rose-900"
                >
                  {passwordError}
                </div>
              )}

              {passwordStatus && (
                <div
                  role="status"
                  className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-emerald-900"
                >
                  {passwordStatus}
                </div>
              )}

              <div>
                <label className="block font-medium text-slate-700">
                  Current Password
                </label>
                <input
                  type="password"
                  required
                  disabled={isDemoMode || mutationInFlight}
                  autoComplete="current-password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  className="mt-1 h-9 w-full rounded-lg border border-slate-200 px-3 text-slate-900 focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="block font-medium text-slate-700">
                    New Password (12+ chars)
                  </label>
                  <input
                    type="password"
                    required
                    minLength={12}
                    disabled={isDemoMode || mutationInFlight}
                    autoComplete="new-password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    className="mt-1 h-9 w-full rounded-lg border border-slate-200 px-3 text-slate-900 focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700">
                    Confirm New Password
                  </label>
                  <input
                    type="password"
                    required
                    minLength={12}
                    disabled={isDemoMode || mutationInFlight}
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    className="mt-1 h-9 w-full rounded-lg border border-slate-200 px-3 text-slate-900 focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={isDemoMode || mutationInFlight}
                title={isDemoMode ? DEMO_MODE_DISABLED_ACTION_MESSAGE : undefined}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Update Password
              </button>
            </form>

            <div className="border-t border-slate-100 pt-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="font-semibold text-slate-900">
                    Sign Out All Devices
                  </p>
                  <p className="mt-0.5 text-slate-500">
                    Immediately revokes every active session token for{' '}
                    <span className="font-medium text-slate-700">
                      {currentUser?.email ?? 'your account'}
                    </span>
                    .
                  </p>
                </div>

                {!confirmLogoutAll ? (
                  <button
                    type="button"
                    disabled={isDemoMode || mutationInFlight}
                    onClick={() => setConfirmLogoutAll(true)}
                    className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 text-xs font-semibold text-rose-800 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    Sign Out All
                  </button>
                ) : (
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={isDemoMode || mutationInFlight}
                      onClick={() => void handleLogoutAll()}
                      className="inline-flex h-9 items-center rounded-lg bg-rose-600 px-3 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                    >
                      Confirm Sign Out All
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmLogoutAll(false)}
                      className="inline-flex h-9 items-center rounded-lg border border-slate-200 px-3 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      Cancel
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        </Card>

        <Card>
          <CardHeader
            title="Workspace Team & Roles"
            subtitle="Tenant-scoped RBAC memberships enforced by backend authorization"
          />
          <div className="space-y-4 p-5 text-xs">
            {isDemoMode ? (
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-slate-600">
                Team membership management is disabled in read-only Demo Mode.
              </div>
            ) : !canViewMembers ? (
              <div className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-slate-600">
                <Users className="h-4 w-4 shrink-0 text-slate-500" />
                <span>
                  Workspace member roster is visible to Workspace Admins,
                  Reviewers, and Viewers.
                </span>
              </div>
            ) : (
              <>
                {membersError && (
                  <div
                    role="alert"
                    className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-rose-900"
                  >
                    {membersError}
                  </div>
                )}

                {membersActionNotice && (
                  <div
                    role="status"
                    className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-emerald-900"
                  >
                    {membersActionNotice}
                  </div>
                )}

                {isWorkspaceAdmin && (
                  <form
                    onSubmit={handleAddMember}
                    className="flex flex-wrap items-end gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3"
                  >
                    <div className="min-w-[180px] flex-1">
                      <label className="block font-medium text-slate-700">
                        Organization Member Email
                      </label>
                      <input
                        type="email"
                        required
                        placeholder="reviewer@firm.in"
                        value={inviteEmail}
                        onChange={(e) => setInviteEmail(e.target.value)}
                        className="mt-1 h-9 w-full rounded-lg border border-slate-200 bg-white px-2.5 text-slate-900 focus:border-indigo-500 focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="block font-medium text-slate-700">
                        Role
                      </label>
                      <select
                        value={inviteRole}
                        onChange={(e) =>
                          setInviteRole(e.target.value as WorkspaceRole)
                        }
                        className="mt-1 h-9 rounded-lg border border-slate-200 bg-white px-2.5 text-slate-900"
                      >
                        {WORKSPACE_ROLE_OPTIONS.map((roleOpt) => (
                          <option key={roleOpt} value={roleOpt}>
                            {roleOpt}
                          </option>
                        ))}
                      </select>
                    </div>
                    <button
                      type="submit"
                      disabled={mutationInFlight || membersBusy}
                      className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-indigo-600 px-3 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                    >
                      <UserPlus className="h-3.5 w-3.5" />
                      Add Member
                    </button>
                  </form>
                )}

                {membersLoading ? (
                  <p className="text-slate-500">Loading workspace team...</p>
                ) : memberships.length === 0 ? (
                  <p className="text-slate-500">
                    No workspace memberships returned.
                  </p>
                ) : (
                  <div className="divide-y divide-slate-100 rounded-lg border border-slate-200">
                    {memberships.map((m) => {
                      const isSelf = currentUser?.id === m.userId;
                      return (
                        <div
                          key={m.id}
                          className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5"
                        >
                          <div className="min-w-0">
                            <p className="truncate font-semibold text-slate-900">
                              {m.fullName}
                              {isSelf ? ' (You)' : ''}
                            </p>
                            <p className="truncate text-[11px] text-slate-500">
                              {m.email}
                            </p>
                          </div>
                          <div className="flex items-center gap-2">
                            {isWorkspaceAdmin ? (
                              <>
                                <select
                                  aria-label={`Role for ${m.email}`}
                                  disabled={membersBusy}
                                  value={m.role}
                                  onChange={(e) =>
                                    void handleUpdateMembership(m.id, {
                                      role: e.target.value as WorkspaceRole,
                                    })
                                  }
                                  className="h-8 rounded border border-slate-200 bg-white px-2 text-[11px] text-slate-800 disabled:opacity-50"
                                >
                                  {WORKSPACE_ROLE_OPTIONS.map((roleOpt) => (
                                    <option key={roleOpt} value={roleOpt}>
                                      {roleOpt}
                                    </option>
                                  ))}
                                </select>
                                <button
                                  type="button"
                                  disabled={membersBusy}
                                  onClick={() =>
                                    void handleUpdateMembership(m.id, {
                                      status:
                                        m.status === 'ACTIVE'
                                          ? 'SUSPENDED'
                                          : 'ACTIVE',
                                    })
                                  }
                                  className={`h-8 rounded border px-2 text-[11px] font-medium disabled:opacity-50 ${
                                    m.status === 'ACTIVE'
                                      ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                                      : 'border-amber-200 bg-amber-50 text-amber-800'
                                  }`}
                                >
                                  {m.status}
                                </button>
                                <button
                                  type="button"
                                  disabled={membersBusy}
                                  title="Remove member"
                                  aria-label={`Remove ${m.email} from workspace`}
                                  onClick={() => setPendingRemoveMember(m)}
                                  className="inline-flex h-8 w-8 items-center justify-center rounded border border-slate-200 text-slate-500 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700 disabled:opacity-50"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              </>
                            ) : (
                              <span className="font-mono text-[11px] font-medium text-slate-700">
                                {m.role} · {m.status}
                              </span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </div>
        </Card>
      </div>

      <ConfirmDialog
        open={pendingRemoveMember !== null}
        tone="danger"
        title="Remove Workspace Member?"
        description={
          pendingRemoveMember ? (
            <p>
              Remove{' '}
              <span className="font-semibold text-slate-900">
                {pendingRemoveMember.fullName}
              </span>{' '}
              (<span className="font-mono">{pendingRemoveMember.email}</span>)
              from this workspace? Existing audit records remain intact.
            </p>
          ) : null
        }
        cancelLabel="Keep Member"
        confirmLabel="Remove Member"
        onCancel={() => setPendingRemoveMember(null)}
        onConfirm={() => {
          const target = pendingRemoveMember;
          setPendingRemoveMember(null);
          if (target) {
            void handleRemoveMembership(target.id, target.email);
          }
        }}
      />
    </div>
  );
}
