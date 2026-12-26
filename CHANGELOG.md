# Changelog

## [0.13.1](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.13.0...hse-lms-mcp-v0.13.1) (2026-12-26)


### Bug Fixes

* clean quiz grades and LMS error messages ([#38](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/38)) ([a9c9118](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/a9c9118db291d8f5a436363f170a5d35648779a4))

## [0.13.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.12.0...hse-lms-mcp-v0.13.0) (2026-12-26)


### Features

* take quizzes through MCP, essay files and ordering questions ([#36](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/36)) ([5153a80](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/5153a8037e57f697aab256d166ec57635d20e38a))

## [0.12.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.11.0...hse-lms-mcp-v0.12.0) (2026-12-26)


### Features

* quiz attempts in the SDK, quiz info and progress in MCP ([#34](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/34)) ([a51c037](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/a51c037c51922423424bfba8fe36e8072bacf269))

## [0.11.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.10.0...hse-lms-mcp-v0.11.0) (2026-12-25)


### Features

* review of finished quiz attempts ([#32](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/32)) ([11f9aab](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/11f9aaba95be5642867c7fab4066af5ea3885869))

## [0.10.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.9.0...hse-lms-mcp-v0.10.0) (2026-12-18)


### Features

* plugins for Claude Code, Claude Desktop and Codex ([#29](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/29)) ([903d0d3](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/903d0d38dbb0487d4d7cc34957f3fb204f0b5386))

## [0.9.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.8.0...hse-lms-mcp-v0.9.0) (2026-12-18)


### Features

* **electives:** every catalog tab, minor, free places and group load ([#24](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/24)) ([57d86e4](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/57d86e42ddcb15ca4ce925f0bf651a9ac7f7eabd))
* **lk:** full personal cabinet coverage: services, request forms, staff, FAQ and small writes ([#28](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/28)) ([380e1ef](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/380e1ef496a4acc5e44c61a779899cc1d6e94980))
* **ruz:** public class timetable of any group or teacher (RUZ data on www.hse.ru) ([#27](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/27)) ([1727fcb](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/1727fcb9696eac6b93a7c56ecefdd3fbf7c13109))
* **servicedesk:** file requests, comment, attach files, customer transitions and approvals on pmo.hse.ru ([#26](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/26)) ([aba03cd](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/aba03cdcd16c2ecbac6a6cd5e3bfebe036649e1d))

## [0.8.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.7.0...hse-lms-mcp-v0.8.0) (2026-12-18)


### Features

* **vkr:** public catalog of graduation theses (www.hse.ru/edu/vkr) ([#22](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/22)) ([dd54828](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/dd54828f7f97b720e59a1a0d50d7668c188599b6))

## [0.7.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.6.0...hse-lms-mcp-v0.7.0) (2026-12-18)


### ⚠ BREAKING CHANGES

* submit_assignment and sop_submit no longer need HSE_LMS_ALLOW_SUBMIT=1 / HSE_LMS_ALLOW_SOP_SUBMIT=1; set them to 0 or use HSE_LMS_DISABLED_TOOLS to keep them off.

### Features

* write tools for course selection; every MCP tool on by default, switchable off ([#20](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/20)) ([a2d6dd4](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/a2d6dd41e983e4422d00d507a8ff4e0de5d27dd0))

## [0.6.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.5.0...hse-lms-mcp-v0.6.0) (2026-12-18)


### Features

* **electives:** МагоЛего catalog with free places ([#18](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/18)) ([267ac8b](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/267ac8b6c855428af9c7aeb21a23002a8d53218c))

## [0.5.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.4.0...hse-lms-mcp-v0.5.0) (2026-12-18)


### Features

* **electives:** catalog of free electives (факультативы) ([#16](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/16)) ([aded1c1](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/aded1c12edd4859f981ab5612dee94883e4c07f7))

## [0.4.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.3.1...hse-lms-mcp-v0.4.0) (2026-12-18)


### Features

* read-only course selection (courseselect.hse.ru) ([#7](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/7)) ([7784401](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/77844011f7febe3fb363946bb0d1cc45a6b209cb))

## [0.3.1](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.3.0...hse-lms-mcp-v0.3.1) (2026-12-17)


### Bug Fixes

* clean the link of lk.hse.ru requests ([#14](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/14)) ([8ceeca2](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/8ceeca2d7e55108adda4dd7c658a882d69168b5a))
* show the request type for service desk requests without a summary ([#12](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/12)) ([776bfcc](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/776bfcc8049cfbda1bab7807143e913164f6a65b))

## [0.3.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.2.0...hse-lms-mcp-v0.3.0) (2026-12-17)


### Features

* read-only HSE service desk (pmo.hse.ru) ([#10](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/10)) ([27baff7](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/27baff78d0c75e75ca3448a9c0b3c8cdf726518f))
* read-only personal cabinet (lk.hse.ru) ([#11](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/11)) ([cbc42d3](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/cbc42d39a6b6c819fc77bc16a45c316c48c580a5))
* student evaluation of teaching (СОП) on lms.hse.ru ([#8](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/8)) ([4c32870](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/4c32870bf7c3f6efceb360decf8e2838bbe59248))

## [0.2.0](https://github.com/AlexeyShalaev/hse-lms-mcp/compare/hse-lms-mcp-v0.1.0...hse-lms-mcp-v0.2.0) (2026-12-01)


### Features

* replace an existing submission with replace=True ([#5](https://github.com/AlexeyShalaev/hse-lms-mcp/issues/5)) ([f14907b](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/f14907ba1bf0e5c15da4abbb916a9087ef393b29))

## 0.1.0 (2026-11-29)


### Features

* initial release ([93aae48](https://github.com/AlexeyShalaev/hse-lms-mcp/commit/93aae48a746229f68bc0f7ebe41f3b004125abe2))

## Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
