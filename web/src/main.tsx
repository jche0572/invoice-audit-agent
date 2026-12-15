// 应用入口根据演示身份展示员工或财务页面，并使用哈希路由隔离接口路径。
import React, { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { FilePlus2, ListChecks, ClipboardList } from 'lucide-react'
import { SubmitPage } from './pages/SubmitPage'
import { MyAuditsPage } from './pages/MyAuditsPage'
import { WorkbenchPage } from './pages/WorkbenchPage'
import { ReviewPage } from './pages/ReviewPage'
import './index.css'
import { IS_EN, t } from './i18n'

// 与 data/generate.py 的员工、部门名单一致（英文版用英文名单）。
export const employees = IS_EN ? [
  'Olivia Smith', 'Liam Nguyen', 'Charlotte Brown', 'Noah Wilson', 'Amelia Taylor',
  'Jack Martin', 'Isla Thompson', 'Oliver White', 'Mia Harris', 'Ethan Walker',
] : [
  '张伟', '李娜', '王强', '刘洋', '陈静', '杨帆', '赵磊', '黄敏', '周杰', '吴婷',
]
export const reviewers = IS_EN ? ['Grace Lee', 'Henry Clark'] : ['王芳', '孙丽']
// 样例生成器只有部门列表；演示身份固定映射到部门供填表使用。
export const departments = IS_EN
  ? ['Marketing', 'Sales', 'Engineering', 'Operations', 'Finance']
  : ['市场部', '销售部', '研发部', '行政部', '财务部']

document.documentElement.lang = IS_EN ? 'en-AU' : 'zh-CN'
document.title = t('报销审核台', 'Invoice Audit Agent')
export const departmentOf = (name: string) =>
  departments[Math.max(0, employees.indexOf(name)) % departments.length]

export function App() {
  const [identity, setIdentity] = useState(() => {
    // 身份里的角色键保持中文；名单换了语言时，旧的本地身份不再有效，回到第一位员工。
    const saved = localStorage.getItem('audit-identity')
    const name = saved?.split(':')[1] || ''
    return saved && (employees.includes(name) || reviewers.includes(name)) ? saved : `员工:${employees[0]}`
  })
  const [role, name] = identity.split(':')

  function changeIdentity(value: string) {
    localStorage.setItem('audit-identity', value)
    setIdentity(value)
  }

  return (
    <HashRouter>
      <div className="app">
        <aside className="sidebar">
          <div className="brand">{t('报销审核台', 'Invoice Audit')}</div>
          <nav>
            {role === '员工' ? (
              <>
                <NavLink className="nav-link" to="/submit">
                  <FilePlus2 size={17} />{t('　提交报销', ' Submit a claim')}
                </NavLink>
                <NavLink className="nav-link" to="/mine">
                  <ClipboardList size={17} />{t('　我的报销', ' My claims')}
                </NavLink>
              </>
            ) : (
              <NavLink className="nav-link" to="/workbench">
                <ListChecks size={17} />{t('　单据工作台', ' Review workbench')}
              </NavLink>
            )}
          </nav>
          <div className="identity">
            {t('当前身份', 'Signed in as')}
            <select
              aria-label={t('当前身份', 'Signed in as')}
              value={identity}
              onChange={event => changeIdentity(event.target.value)}
            >
              {employees.map(person => (
                <option key={person} value={`员工:${person}`}>{t('员工', 'Employee')} · {person}</option>
              ))}
              {reviewers.map(person => (
                <option key={person} value={`复核员:${person}`}>{t('财务复核', 'Finance reviewer')} · {person}</option>
              ))}
            </select>
            <small>{t('演示用身份切换，不是登录。正式环境需接入身份认证。', 'Demo role switcher, not a login. Production would use company single sign-on.')}</small>
          </div>
        </aside>
        <main className="main">
          <Routes>
            <Route
              path="/submit"
              element={role === '员工'
                ? <SubmitPage employee={name} department={departmentOf(name)} />
                : <Navigate to="/workbench" />}
            />
            <Route
              path="/mine"
              element={role === '员工'
                ? <MyAuditsPage employee={name} /> : <Navigate to="/workbench" />}
            />
            <Route
              path="/workbench"
              element={role === '复核员' ? <WorkbenchPage /> : <Navigate to="/submit" />}
            />
            <Route
              path="/review/:auditId"
              element={role === '复核员'
                ? <ReviewPage reviewer={name} /> : <Navigate to="/submit" />}
            />
            <Route
              path="*"
              element={<Navigate to={role === '员工' ? '/submit' : '/workbench'} />}
            />
          </Routes>
        </main>
      </div>
    </HashRouter>
  )
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode><App /></React.StrictMode>,
)
