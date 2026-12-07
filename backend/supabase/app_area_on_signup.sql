-- Sets the server-controlled app_metadata.app_area claim for every new account of ONE Supabase project.
-- The backend rejects tokens without it, and clients cannot set app_metadata themselves.
-- Run once per project in the Supabase SQL editor (never mix areas):
--   NIKNOLIG project:         app_area = 'niknolig'
--   NIKNOLIG Defense project: app_area = 'niknolig-defense'
-- Edit the single literal below before running. Existing accounts: tools/provision_app_area.py.
create or replace function public.set_app_area_on_signup()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  new.raw_app_meta_data :=
    coalesce(new.raw_app_meta_data, '{}'::jsonb) || jsonb_build_object('app_area', 'niknolig');
  return new;
end;
$$;

drop trigger if exists set_app_area_on_signup on auth.users;
create trigger set_app_area_on_signup
  before insert on auth.users
  for each row execute function public.set_app_area_on_signup();
