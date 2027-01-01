-- Row Level Security for contract ownership.
--
-- Layer 3 of the four layers named in the specification (Supabase RLS,
-- backend API, frontend route, UI button). The backend already filters
-- Contract.owner_id == actor.id; this closes the gap for any client that
-- talks to Postgres directly, bypassing the API.
--
-- IMPORTANT: this script assumes the Supabase role is the one connecting.
-- If your app connects as a table owner, RLS is bypassed by default because
-- table owners hold BYPASSRLS unless explicitly revoked -- see the final
-- section on how to verify enforcement.

-- ---------------------------------------------------------------------------
-- Helper: the caller's user id, taken from the JWT Supabase injects.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.current_app_user_id()
RETURNS uuid
LANGUAGE sql
STABLE
AS $$
  SELECT NULLIF(
    current_setting('request.jwt.claims', true)::jsonb ->> 'sub',
    ''
  )::uuid
$$;

-- ---------------------------------------------------------------------------
-- contracts: a requester sees only their own rows; reviewer roles see all.
-- ---------------------------------------------------------------------------
ALTER TABLE public.contracts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.contracts FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS contracts_select_policy ON public.contracts;
CREATE POLICY contracts_select_policy ON public.contracts
  FOR SELECT
  USING (
    owner_id = public.current_app_user_id()
    OR EXISTS (
      SELECT 1 FROM public.users u
      WHERE u.auth_user_id = public.current_app_user_id()::text
        AND u.role IN ('admin', 'legal', 'manager', 'finance',
                       'compliance_security', 'executive')
    )
  );

-- Writes are Admin-only. A requester creates contracts through the API, which
-- sets owner_id from the authenticated actor; direct writes are not permitted.
DROP POLICY IF EXISTS contracts_admin_write_policy ON public.contracts;
CREATE POLICY contracts_admin_write_policy ON public.contracts
  FOR ALL
  USING (
    EXISTS (
      SELECT 1 FROM public.users u
      WHERE u.auth_user_id = public.current_app_user_id()::text
        AND u.role = 'admin'
    )
  )
  WITH CHECK (
    EXISTS (
      SELECT 1 FROM public.users u
      WHERE u.auth_user_id = public.current_app_user_id()::text
        AND u.role = 'admin'
    )
  );

-- ---------------------------------------------------------------------------
-- users: only admins may read the account table. Without this, any
-- authenticated user could enumerate every colleague's email and role.
-- ---------------------------------------------------------------------------
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS users_self_or_admin_policy ON public.users;
CREATE POLICY users_self_or_admin_policy ON public.users
  FOR SELECT
  USING (
    auth_user_id = public.current_app_user_id()::text
    OR EXISTS (
      SELECT 1 FROM public.users u
      WHERE u.auth_user_id = public.current_app_user_id()::text
        AND u.role = 'admin'
    )
  );

-- User provisioning is Admin-only; self-registration is not permitted.
DROP POLICY IF EXISTS users_admin_write_policy ON public.users;
CREATE POLICY users_admin_write_policy ON public.users
  FOR ALL
  USING (
    EXISTS (
      SELECT 1 FROM public.users u
      WHERE u.auth_user_id = public.current_app_user_id()::text
        AND u.role = 'admin'
    )
  )
  WITH CHECK (
    EXISTS (
      SELECT 1 FROM public.users u
      WHERE u.auth_user_id = public.current_app_user_id()::text
        AND u.role = 'admin'
    )
  );

-- ---------------------------------------------------------------------------
-- Approval steps: a reviewer may only read steps for their own role.
-- ---------------------------------------------------------------------------
ALTER TABLE public.approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.approvals FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS approvals_role_scoped_policy ON public.approvals;
CREATE POLICY approvals_role_scoped_policy ON public.approvals
  FOR SELECT
  USING (
    EXISTS (
      SELECT 1 FROM public.users u
      WHERE u.auth_user_id = public.current_app_user_id()::text
        AND (u.role = 'admin' OR u.role = approvals.required_role)
    )
  );

-- ---------------------------------------------------------------------------
-- Verification checklist (run as the application role):
--
--   SET ROLE app_user;
--   SET request.jwt.claims = '{"sub":"<requester-uuid>"}';
--   SELECT count(*) FROM contracts;   -- expect only that requester's rows
--
-- If the count is larger, the connection role owns the tables and RLS is being
-- bypassed. Revoke ownership so the policy applies:
--
--   ALTER TABLE public.contracts OWNER TO postgres;
--   GRANT SELECT, INSERT, UPDATE, DELETE ON public.contracts TO app_user;
--
-- Also confirm the application never connects as the table owner, since owners
-- bypass RLS unless FORCE is set (it is set above) or ownership is transferred.
-- ---------------------------------------------------------------------------