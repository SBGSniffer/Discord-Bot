import type { GuildMember, Interaction, User } from "discord.js";
import type { BotConfig } from "../config/env.js";

type RoleBearingUser = User | GuildMember;

function roleIds(user: RoleBearingUser): Set<string> {
  if (!("roles" in user) || Array.isArray(user.roles)) return new Set();
  return new Set(user.roles.cache.keys());
}

export function hasOwnerRole(user: RoleBearingUser, config: BotConfig): boolean {
  const roles = roleIds(user);
  return config.ownerRoleIds.some((id) => roles.has(id));
}

export function hasAdminRole(user: RoleBearingUser, config: BotConfig): boolean {
  const roles = roleIds(user);
  return config.adminRoleIds.some((id) => roles.has(id));
}

export function isBotAdmin(user: RoleBearingUser, config: BotConfig): boolean {
  return hasOwnerRole(user, config) || hasAdminRole(user, config);
}

export function canManage(interaction: Interaction, config: BotConfig): boolean {
  if (!interaction.inGuild()) return false;
  return hasOwnerRole(interaction.member as GuildMember, config)
    || hasAdminRole(interaction.member as GuildMember, config)
    || interaction.memberPermissions?.has("Administrator") === true;
}
