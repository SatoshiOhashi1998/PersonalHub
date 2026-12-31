# Activity Town Game

## Core loop

The game converts activity records into resources and character experience. Use the **活動記録の報酬を反映** action in MyProgress to process new activity, collect daily building production, and refresh the town state.

- Habit record: 10 XP per newly processed record.
- YouTube channel-tag event: 5 XP per newly processed video / watch-date / configured-tag combination.
- Character level requirement: current level × 100 XP. Excess XP carries over.
- Reprocessing an already processed activity does not grant resources or XP again.

## Reward settings

Reward rules support:

- `habit`: source key is the habit ID.
- `youtube_tag`: source key is a tag assigned to a YouTube channel in the shared YouTube cache.

Reward-setting changes become effective from the next JST calendar day. Historical activity uses the rule set effective on its activity date and is not retroactively rewarded by later settings.

YouTube tag rewards use PersonalHub watch-history comments in the format `視聴日: YYYY-MM-DD`. The video ID is resolved through `YouTubeDB`, and the channel's current tags are matched against enabled rules. A video watched on multiple dates can be rewarded once per date and tag. Multiple configured tags on one channel can each grant their configured rewards.

## Character unlocks

| Building | Required character level |
| --- | ---: |
| House | 1 |
| Farm | 1 |
| Library | 1 |
| Workshop | 2 |
| Market | 3 |
| Observatory | 5 |

## Construction costs

| Building | Wood | Stone | Knowledge |
| --- | ---: | ---: | ---: |
| House | 10 | 5 | 0 |
| Farm | 8 | 2 | 0 |
| Library | 12 | 8 | 5 |
| Workshop | 20 | 15 | 3 |
| Market | 25 | 10 | 10 |
| Observatory | 40 | 30 | 25 |

## Daily production

Each building produces once per JST day when the activity reward collection action is run. Production scales with building level.

| Building | Daily production per level |
| --- | --- |
| House | 1 coin |
| Farm | 2 food |
| Library | 1 knowledge |
| Workshop | 1 wood |
| Market | 2 coins |
| Observatory | 2 knowledge |

## Upgrades and land

- Buildings can be upgraded to a maximum of level 5.
- Upgrading a building from level L costs 15 × L wood, 8 × L stone, and 3 × L knowledge.
- Land can only be expanded to a plot adjacent by one of the four cardinal directions to an unlocked plot.
- The first expansion costs 20 wood and 10 stone. Each subsequent expansion adds 10 wood and 5 stone to the previous expansion cost.

## Progress display

The game state includes the latest 20 resource transactions and five derived milestones: character level 2, five unlocked plots, three placed buildings, a market, and an observatory.

## Development-only resource grant

The `/api/my-progress/game/debug/resources` endpoint is disabled unless Flask is running in testing mode or `GAME_DEBUG_TOOLS=True` is explicitly configured. The MyProgress UI does not expose this endpoint.
