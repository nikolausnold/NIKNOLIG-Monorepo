-- Sets the server-controlled app_metadata.app_area claim to 'niknolig-defense' for every new account of the
-- NIKNOLIG Defense Supabase project. Run once in that project's SQL editor and ONLY there (never mix areas).
-- The backend rejects tokens without the claim; clients cannot set app_metadata themselves.
-- Existing accounts: tools/provision_app_area.py.
create or replace function public.set_app_area_on_signup()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  new.raw_app_meta_data :=
    coalesce(new.raw_app_meta_data, '{}'::jsonb) || jsonb_build_object('app_area', 'niknolig-defense');
  return new;
end;
$$;

drop trigger if exists set_app_area_on_signup on auth.users;
create trigger set_app_area_on_signup
  before insert on auth.users
  for each row execute function public.set_app_area_on_signup();
