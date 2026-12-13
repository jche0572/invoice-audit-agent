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

export const employees = [
  '张伟', '李娜', '王强', '刘洋', '陈静', '杨帆', '赵磊', '黄敏', '周杰', '吴婷',
]
export const reviewers = ['王芳', '孙丽']
// 样例生成器只有部门列表；演示身份固定映射到部门供填表使用。
export const departments = ['市场部', '销售部', '研发部', '行政部', '财务部']
export const departmentOf = (name: string) =>
  departments[Math.max(0, employees.indexOf(name)) % departments.length]

export function App() {
  const [identity, setIdentity] = useState(
    () => localStorage.getItem('audit-identity') || `员工:${employees[0]}`,
  )
  const [role, name] = identity.split(':')

  function changeIdentity(value: string) {
    localStorage.setItem('audit-identity', value)
    setIdentity(value)
  }

  return (
    <HashRouter>
      <div className="app">
        <aside className="sidebar">
          <div className="brand">报销审核台</div>
          <nav>
            {role === '员工' ? (
              <>
                <NavLink className="nav-link" to="/submit">
                  <FilePlus2 size={17} />　提交报销
                </NavLink>
                <NavLink className="nav-link" to="/mine">
                  <ClipboardList size={17} />　我的报销
                </NavLink>
              </>
            ) : (
              <NavLink className="nav-link" to="/workbench">
                <ListChecks size={17} />　单据工作台
              </NavLink>
            )}
          </nav>
          <div className="identity">
            当前身份
            <select
              aria-label="当前身份"
              value={identity}
              onChange={event => changeIdentity(event.target.value)}
            >
              {employees.map(person => (
                <option key={person} value={`员工:${person}`}>员工 · {person}</option>
              ))}
              {reviewers.map(person => (
                <option key={person} value={`复核员:${person}`}>财务复核 · {person}</option>
              ))}
            </select>
            <small>演示用身份切换，不是登录。正式环境需接入身份认证。</small>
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
